package com.antigravity.watchdial

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs
import kotlin.math.sqrt

class AudioUplink(
    private val hostIpProvider: () -> String
) {
    private val tag = "AgyAudioUplink"
    private val running = AtomicBoolean(false)
    private val muted = AtomicBoolean(false)
    val levelPct = AtomicInteger(0)

    private var worker: Thread? = null

    fun isStreaming(): Boolean = running.get()

    fun setMuted(value: Boolean) {
        muted.set(value)
        if (value) levelPct.set(0)
    }

    @SuppressLint("MissingPermission")
    fun start(): Boolean {
        if (!running.compareAndSet(false, true)) {
            muted.set(false)
            return true
        }
        muted.set(false)
        worker = Thread({ streamLoop() }, "agy-mic-tx").apply {
            isDaemon = true
            priority = Thread.MAX_PRIORITY - 1
            start()
        }
        return true
    }

    fun stop() {
        running.set(false)
        levelPct.set(0)
        worker?.interrupt()
        worker = null
    }

    @SuppressLint("MissingPermission")
    private fun streamLoop() {
        val frameSamples = Protocol.FRAME_SAMPLES
        val frameBytes = frameSamples * 2
        val packetBuf = ByteArray(4 + frameBytes)
        val pcmBuf = ByteArray(frameBytes)
        val minBuf = AudioRecord.getMinBufferSize(
            Protocol.SAMPLE_RATE_HZ,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(frameBytes * 4)

        var recorder: AudioRecord? = null
        var sock: DatagramSocket? = null
        var seq = 0
        var cachedIp = ""
        var cachedAddr: InetAddress? = null

        try {
            recorder = createRecorder(minBuf)
            if (recorder == null || recorder.state != AudioRecord.STATE_INITIALIZED) {
                Log.e(tag, "AudioRecord failed to initialize")
                running.set(false)
                return
            }
            sock = DatagramSocket()
            recorder.startRecording()
            Log.i(tag, "Mic uplink started -> UDP ${Protocol.MIC_PORT} @ 16kHz mono")

            while (running.get() && !Thread.currentThread().isInterrupted) {
                var filled = 0
                while (filled < frameBytes && running.get()) {
                    val read = recorder.read(pcmBuf, filled, frameBytes - filled)
                    if (read > 0) {
                        filled += read
                    } else if (read < 0) {
                        Log.w(tag, "AudioRecord read error=$read")
                        break
                    }
                }
                if (filled < frameBytes || !running.get()) break

                if (muted.get()) {
                    levelPct.set(0)
                    continue
                }

                // Compute normalized RMS level for live dual halo & equalizer bars
                var sumSq = 0.0
                var peak = 0
                var i = 0
                while (i < frameBytes) {
                    val lo = pcmBuf[i].toInt() and 0xFF
                    val hi = pcmBuf[i + 1].toInt()
                    val s = (hi shl 8) or lo
                    val absS = abs(s)
                    if (absS > peak) peak = absS
                    sumSq += (s * s).toDouble()
                    i += 2
                }
                val rms = sqrt(sumSq / frameSamples.toDouble())
                val pct = ((rms / 3600.0) * 85.0 + (peak / 28000.0) * 15.0)
                    .toInt()
                    .coerceIn(0, 100)
                levelPct.set(pct)

                val ip = hostIpProvider()
                if (ip != cachedIp || cachedAddr == null) {
                    cachedIp = ip
                    cachedAddr = try {
                        InetAddress.getByName(ip)
                    } catch (_: Exception) {
                        null
                    }
                }
                val addr = cachedAddr ?: continue

                Protocol.buildMicHeader(seq++, packetBuf)
                System.arraycopy(pcmBuf, 0, packetBuf, 4, frameBytes)
                try {
                    sock.send(DatagramPacket(packetBuf, packetBuf.size, addr, Protocol.MIC_PORT))
                } catch (_: Exception) {
                }
            }
        } catch (e: Exception) {
            Log.e(tag, "Mic uplink exception: ${e.message}")
        } finally {
            levelPct.set(0)
            running.set(false)
            try {
                recorder?.stop()
            } catch (_: Exception) {
            }
            try {
                recorder?.release()
            } catch (_: Exception) {
            }
            try {
                sock?.close()
            } catch (_: Exception) {
            }
            Log.i(tag, "Mic uplink stopped")
        }
    }

    @SuppressLint("MissingPermission")
    private fun createRecorder(bufferSize: Int): AudioRecord? {
        val sources = intArrayOf(
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            MediaRecorder.AudioSource.MIC
        )
        for (src in sources) {
            try {
                val rec = AudioRecord(
                    src,
                    Protocol.SAMPLE_RATE_HZ,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferSize
                )
                if (rec.state == AudioRecord.STATE_INITIALIZED) {
                    return rec
                }
                rec.release()
            } catch (_: Exception) {
            }
        }
        return null
    }
}
