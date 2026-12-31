package com.antigravity.watchdial

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.SocketTimeoutException
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

class BridgeClient(
    private val batteryProvider: () -> Int,
    private val onStateChanged: (BridgeState) -> Unit
) {
    private val tag = "AgyBridgeClient"
    private val mainHandler = Handler(Looper.getMainLooper())
    private val running = AtomicBoolean(false)
    private val txExecutor = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "agy-udp-tx").apply { isDaemon = true }
    }

    @Volatile
    private var socket: DatagramSocket? = null
    @Volatile
    private var hostIp: String = Protocol.DEFAULT_HOST_IP
    @Volatile
    private var hostAddr: InetAddress? = null
    @Volatile
    private var audioStreaming: Boolean = false
    @Volatile
    private var state: BridgeState = BridgeState()
    @Volatile
    private var lastRxElapsedMs: Long = 0L

    private var rxThread: Thread? = null
    private var helloTask: ScheduledFuture<*>? = null
    private var suppressActiveUntilMs: Long = 0L

    private val tpFrameSeq = AtomicInteger(0)
    private val tpGestureSeq = AtomicInteger(0)
    private val slotNames = Array(Protocol.MAX_SLOTS) { "CHAT ${it + 1}" }
    private val stateLock = Any()

    fun getHostIp(): String = hostIp

    fun getState(): BridgeState = state

    fun setHostIp(newIp: String) {
        val cleaned = newIp.trim().ifEmpty { Protocol.DEFAULT_HOST_IP }
        hostIp = cleaned
        synchronized(stateLock) {
            state = state.copy(hostIp = cleaned)
        }
        txExecutor.execute {
            hostAddr = resolveAddress(cleaned)
            sendHelloInternal()
        }
        publishState()
    }

    fun setAudioStreaming(streaming: Boolean) {
        audioStreaming = streaming
        sendHelloNow()
    }

    fun start(initialHostIp: String) {
        hostIp = initialHostIp.trim().ifEmpty { Protocol.DEFAULT_HOST_IP }
        synchronized(stateLock) {
            state = state.copy(hostIp = hostIp)
        }
        if (!running.compareAndSet(false, true)) {
            sendHelloNow()
            return
        }

        val sock = openCtrlSocket()
        socket = sock
        txExecutor.execute {
            hostAddr = resolveAddress(hostIp)
            sendHelloInternal()
        }

        rxThread = Thread({ rxLoop(sock) }, "agy-udp-rx").apply {
            isDaemon = true
            start()
        }

        helloTask = txExecutor.scheduleAtFixedRate({
            if (running.get()) {
                sendHelloInternal()
                checkOnlineTimeout()
            }
        }, 1200L, 2000L, TimeUnit.MILLISECONDS)
    }

    fun stop() {
        if (!running.compareAndSet(true, false)) return
        helloTask?.cancel(false)
        helloTask = null
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        socket = null
        rxThread = null
    }

    fun shutdown() {
        stop()
        txExecutor.shutdownNow()
    }

    fun sendHelloNow() {
        if (!running.get()) return
        txExecutor.execute { sendHelloInternal() }
    }

    fun selectSlot(slot: Int, mode: Int = 0) {
        val clamped = slot.coerceIn(0, (state.slotCount - 1).coerceAtLeast(0))
        synchronized(stateLock) {
            suppressActiveUntilMs = SystemClock.elapsedRealtime() + 1800L
            state = state.copy(activeSlot = clamped)
        }
        publishState()
        sendRaw(Protocol.buildSelectSlot(clamped, mode))
    }

    fun switchProject(direction: Int) {
        sendRaw(Protocol.buildSwitchProject(direction))
    }

    fun stopAgent() {
        sendRaw(Protocol.buildStopAgent())
    }

    fun sendKeyCombo(modifier: Int, hidCode: Int) {
        sendRaw(Protocol.buildKeyCombo(modifier, hidCode))
    }

    fun sendKeyComboDelayed(modifier: Int, hidCode: Int, delayMs: Long) {
        if (!running.get()) return
        txExecutor.schedule(
            { sendRawInternal(Protocol.buildKeyCombo(modifier, hidCode)) },
            delayMs.coerceAtLeast(0L),
            TimeUnit.MILLISECONDS
        )
    }

    fun sendTtsToggle(pauseMode: Boolean = false) {
        sendRaw(Protocol.buildTtsCmd(Protocol.CMD_TTS_TOGGLE, if (pauseMode) 1 else 0))
    }

    fun sendTtsStop() {
        sendRaw(byteArrayOf(Protocol.CMD_TTS_STOP))
    }

    fun sendTtsCycleVoice() {
        sendRaw(Protocol.buildTtsCmd(Protocol.CMD_TTS_SET_VOICE, 0xFF))
    }

    fun sendTtsCycleOutput() {
        sendRaw(Protocol.buildTtsCmd(Protocol.CMD_TTS_SET_OUTPUT, 0xFF))
    }

    fun sendTtsSetOutput(outMode: Int) {
        sendRaw(Protocol.buildTtsCmd(Protocol.CMD_TTS_SET_OUTPUT, outMode))
    }

    fun sendTtsSetTone(toneIdx: Int) {
        sendRaw(Protocol.buildTtsCmd(Protocol.CMD_TTS_SET_TONE, toneIdx.coerceIn(0, 3)))
    }

    fun sendTpMode(active: Boolean, submode: Int, flags: Int = 0) {
        sendRaw(Protocol.buildTpMode(active, submode, flags))
    }

    fun sendTpGesture(gestureId: Int, arg0: Int = 0, arg1: Int = 0) {
        val seq = tpGestureSeq.incrementAndGet()
        sendRaw(Protocol.buildTpGesture(seq, gestureId, arg0, arg1))
    }

    fun sendTpFrame(
        flags: Int,
        nFingers: Int,
        dx: Int,
        dy: Int,
        sx: Int,
        sy: Int,
        pinch: Int,
        x0: Int,
        y0: Int,
        speedU8: Int,
        angleQ8: Int
    ) {
        val seq = tpFrameSeq.incrementAndGet()
        sendRaw(
            Protocol.buildTpFrame(
                seq = seq,
                flags = flags,
                nFingers = nFingers,
                dx = dx,
                dy = dy,
                sx = sx,
                sy = sy,
                pinch = pinch,
                x0 = x0,
                y0 = y0,
                speedU8 = speedU8,
                angleQ8 = angleQ8
            )
        )
    }

    private fun openCtrlSocket(): DatagramSocket {
        return try {
            DatagramSocket(null).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 350
                bind(InetSocketAddress(Protocol.CTRL_PORT))
            }
        } catch (e: Exception) {
            Log.w(tag, "Port ${Protocol.CTRL_PORT} unavailable, using ephemeral port: ${e.message}")
            DatagramSocket(null).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 350
                bind(InetSocketAddress(0))
            }
        }
    }

    private fun resolveAddress(ip: String): InetAddress? {
        return try {
            InetAddress.getByName(ip)
        } catch (e: Exception) {
            Log.w(tag, "Cannot resolve host IP '$ip': ${e.message}")
            null
        }
    }

    private fun sendHelloInternal() {
        val pkt = Protocol.buildHello(batteryProvider(), audioStreaming)
        sendRawInternal(pkt)
    }

    private fun sendRaw(payload: ByteArray) {
        if (!running.get()) return
        txExecutor.execute { sendRawInternal(payload) }
    }

    private fun sendRawInternal(payload: ByteArray) {
        val sock = socket ?: return
        val addr = hostAddr ?: resolveAddress(hostIp)?.also { hostAddr = it } ?: return
        try {
            val dp = DatagramPacket(payload, payload.size, addr, Protocol.CTRL_PORT)
            sock.send(dp)
        } catch (e: Exception) {
            Log.w(tag, "UDP send failed: ${e.message}")
        }
    }

    private fun rxLoop(sock: DatagramSocket) {
        val buf = ByteArray(512)
        while (running.get() && !sock.isClosed) {
            try {
                val dp = DatagramPacket(buf, buf.size)
                sock.receive(dp)
                if (dp.length <= 0) continue
                val data = dp.data.copyOfRange(dp.offset, dp.offset + dp.length)
                handleInboundPacket(data)
            } catch (_: SocketTimeoutException) {
                checkOnlineTimeout()
            } catch (e: Exception) {
                if (running.get()) {
                    Log.w(tag, "UDP rx error: ${e.message}")
                }
            }
        }
    }

    private fun handleInboundPacket(data: ByteArray) {
        val now = SystemClock.elapsedRealtime()
        lastRxElapsedMs = now
        val cmd = data[0]
        var changed = false

        synchronized(stateLock) {
            val prev = state
            if (!prev.online) {
                state = prev.copy(online = true, lastRxMs = now)
                changed = true
            }
            when (cmd) {
                Protocol.CMD_SET_SLOT -> if (data.size >= 6) {
                    val slot = data[1].toInt() and 0xFF
                    val total = (data[2].toInt() and 0xFF).coerceIn(1, Protocol.MAX_SLOTS)
                    val active = (data[3].toInt() and 0xFF).coerceIn(0, total - 1)
                    if (slot in 0 until Protocol.MAX_SLOTS) {
                        val name = Protocol.decodeAscii(data, 5, data.size - 5)
                            .ifEmpty { "CHAT ${slot + 1}" }
                        slotNames[slot] = name
                        val keepLocalActive = now < suppressActiveUntilMs
                        state = state.copy(
                            online = true,
                            slotCount = total,
                            activeSlot = if (keepLocalActive) state.activeSlot.coerceIn(0, total - 1) else active,
                            slots = slotNames.toList(),
                            lastRxMs = now
                        )
                        changed = true
                    }
                }

                Protocol.CMD_SET_ACTIVE -> if (data.size >= 2) {
                    val total = if (data.size >= 3) {
                        (data[2].toInt() and 0xFF).coerceIn(1, Protocol.MAX_SLOTS)
                    } else {
                        state.slotCount
                    }
                    val active = (data[1].toInt() and 0xFF).coerceIn(0, total - 1)
                    if (now >= suppressActiveUntilMs) {
                        state = state.copy(
                            online = true,
                            slotCount = total,
                            activeSlot = active,
                            lastRxMs = now
                        )
                        changed = true
                    }
                }

                Protocol.CMD_SET_SECTION -> if (data.size >= 2) {
                    val sec = Protocol.decodeAscii(data, 1, data.size - 1)
                    if (sec.isNotEmpty()) {
                        state = state.copy(online = true, sectionName = sec, lastRxMs = now)
                        changed = true
                    }
                }

                Protocol.CMD_SET_UI_STATE -> if (data.size >= 2) {
                    val flags = data[1].toInt() and 0xFF
                    val working = (flags and 0x01) != 0
                    val draft = (flags and 0x02) != 0
                    if (working != state.agentWorking || draft != state.hasDraftText) {
                        state = state.copy(
                            online = true,
                            agentWorking = working,
                            hasDraftText = draft,
                            lastRxMs = now
                        )
                        changed = true
                    }
                }

                Protocol.CMD_TTS_STATE -> if (data.size >= 4) {
                    val ttsSt = data[1].toInt() and 0xFF
                    val outMode = data[2].toInt() and 0xFF
                    val voiceIdx = data[3].toInt() and 0xFF
                    val toneIdx = if (data.size >= 5) (data[4].toInt() and 0xFF).coerceIn(0, 3) else state.ttsToneIdx
                    state = state.copy(
                        online = true,
                        ttsState = ttsSt,
                        ttsOutputMode = outMode,
                        ttsVoiceIdx = voiceIdx,
                        ttsToneIdx = toneIdx,
                        lastRxMs = now
                    )
                    changed = true
                }

                Protocol.CMD_TP_FEEDBACK -> if (data.size >= 6) {
                    val cmode = data[1].toInt() and 0xFF
                    val flags = data[2].toInt() and 0xFF
                    val ang = data[3].toInt() and 0xFF
                    val ttype = data[4].toInt() and 0xFF
                    val pseq = data[5].toInt() and 0xFF
                    val lbl = if (data.size > 6) Protocol.decodeAscii(data, 6, data.size - 6) else ""
                    state = state.copy(
                        online = true,
                        tpCursorMode = cmode,
                        tpFlags = flags,
                        tpAngleDegU8 = ang,
                        tpTargetType = ttype,
                        tpPulseSeq = pseq,
                        tpLabel = lbl,
                        lastRxMs = now
                    )
                    changed = true
                }

                Protocol.CMD_PING -> {
                    state = state.copy(online = true, lastRxMs = now)
                }
            }
        }

        if (changed) {
            publishState()
        }
    }

    private fun checkOnlineTimeout() {
        val now = SystemClock.elapsedRealtime()
        val timedOut = state.online && lastRxElapsedMs > 0L && (now - lastRxElapsedMs) > 10_000L
        if (timedOut) {
            synchronized(stateLock) {
                state = state.copy(online = false)
            }
            publishState()
        }
    }

    private fun publishState() {
        val snapshot = state
        mainHandler.post { onStateChanged(snapshot) }
    }
}
