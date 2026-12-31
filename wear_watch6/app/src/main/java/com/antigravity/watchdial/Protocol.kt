package com.antigravity.watchdial

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.StandardCharsets

object Protocol {
    const val DEFAULT_HOST_IP = "192.168.1.187"
    const val CTRL_PORT = 18765
    const val MIC_PORT = 18766
    const val TTS_PORT = 18767

    const val MAX_SLOTS = 8
    const val SAMPLE_RATE_HZ = 16000
    const val FRAME_SAMPLES = 320 // 20 ms @ 16 kHz

    // Outbound/inbound control opcodes (UDP 18765)
    const val CMD_SET_SLOT: Byte = 0x01
    const val CMD_SET_ACTIVE: Byte = 0x02
    const val CMD_PING: Byte = 0x03
    const val CMD_SET_SECTION: Byte = 0x04
    const val CMD_SET_UI_STATE: Byte = 0x05

    const val CMD_SELECT_SLOT: Byte = 0x10
    const val CMD_SWITCH_PROJECT: Byte = 0x11
    const val CMD_STOP_AGENT: Byte = 0x12
    const val CMD_KEY_COMBO: Byte = 0x13
    const val CMD_HELLO: Byte = 0x14

    // Trackpad opcodes (0x20..0x2F)
    const val CMD_TP_MODE: Byte = 0x20
    const val CMD_TP_FRAME: Byte = 0x21
    const val CMD_TP_GESTURE: Byte = 0x22
    const val CMD_TP_FEEDBACK: Byte = 0x28

    const val TP_FLAG_TOUCH_ACTIVE = 1 shl 0
    const val TP_FLAG_DRAGGING = 1 shl 1
    const val TP_FLAG_TWO_FINGER = 1 shl 2
    const val TP_FLAG_FIRST_FRAME = 1 shl 3
    const val TP_FLAG_LAST_FRAME = 1 shl 4
    const val TP_FLAG_MANUAL_REQ = 1 shl 5

    const val TP_GESTURE_TAP_LEFT = 1
    const val TP_GESTURE_TAP_RIGHT = 2
    const val TP_GESTURE_DOUBLE_TAP = 3
    const val TP_GESTURE_DRAG_START = 4
    const val TP_GESTURE_DRAG_END = 5
    const val TP_GESTURE_RELEASE_ALL = 6

    const val TP_CMODE_IDLE = 0
    const val TP_CMODE_MAGNETIC = 1
    const val TP_CMODE_MANUAL = 2
    const val TP_CMODE_DRAG = 3
    const val TP_CMODE_PINCH = 4
    const val TP_CMODE_SCROLL = 5

    // TTS opcodes (0x30..0x3F)
    const val CMD_TTS_TOGGLE: Byte = 0x30
    const val CMD_TTS_STOP: Byte = 0x31
    const val CMD_TTS_PAUSE: Byte = 0x32
    const val CMD_TTS_SET_OUTPUT: Byte = 0x33
    const val CMD_TTS_SET_VOICE: Byte = 0x34
    const val CMD_TTS_SET_TONE: Byte = 0x35
    const val CMD_TTS_STATE: Byte = 0x38

    const val TTS_STATE_IDLE = 0
    const val TTS_STATE_LOADING = 1
    const val TTS_STATE_PLAYING = 2
    const val TTS_STATE_PAUSED = 3
    const val TTS_STATE_ERROR = 4

    const val TTS_OUT_PC = 0
    const val TTS_OUT_WATCH = 1 // esp32 / UDP 18767 downlink
    const val TTS_OUT_BOTH = 2

    // HID keyboard shortcuts (mod, usageId)
    const val MOD_NONE = 0x00
    const val MOD_CTRL = 0x01

    const val KEY_A = 0x04
    const val KEY_C = 0x06
    const val KEY_D = 0x07
    const val KEY_M = 0x10
    const val KEY_ENTER = 0x28
    const val KEY_BACKSPACE = 0x2A
    const val KEY_PAGE_UP = 0x4B
    const val KEY_PAGE_DOWN = 0x4E

    // Audio stream magics
    const val MIC_MAGIC_0: Byte = 0xA5.toByte()
    const val MIC_MAGIC_1: Byte = 0x5A
    const val TTS_MAGIC_0: Byte = 0xA5.toByte()
    const val TTS_MAGIC_1: Byte = 0x5B

    fun buildHello(batteryPct: Int, audioStreaming: Boolean): ByteArray {
        val flags = if (audioStreaming) 0x02 else 0x00
        return byteArrayOf(
            CMD_HELLO,
            batteryPct.coerceIn(0, 100).toByte(),
            flags.toByte()
        )
    }

    fun buildSelectSlot(slot: Int, mode: Int = 0): ByteArray = byteArrayOf(
        CMD_SELECT_SLOT,
        slot.coerceIn(0, MAX_SLOTS - 1).toByte(),
        mode.toByte()
    )

    fun buildSwitchProject(direction: Int): ByteArray = byteArrayOf(
        CMD_SWITCH_PROJECT,
        if (direction != 0) 1 else 0
    )

    fun buildStopAgent(): ByteArray = byteArrayOf(CMD_STOP_AGENT)

    fun buildKeyCombo(modifier: Int, hidCode: Int): ByteArray = byteArrayOf(
        CMD_KEY_COMBO,
        modifier.toByte(),
        hidCode.toByte()
    )

    fun buildTtsCmd(opcode: Byte, arg: Int): ByteArray = byteArrayOf(
        opcode,
        (arg and 0xFF).toByte()
    )

    fun buildTpMode(active: Boolean, submode: Int, flags: Int = 0): ByteArray = byteArrayOf(
        CMD_TP_MODE,
        if (active) 1 else 0,
        submode.toByte(),
        flags.toByte()
    )

    fun buildTpGesture(seq: Int, gestureId: Int, arg0: Int = 0, arg1: Int = 0): ByteArray =
        byteArrayOf(
            CMD_TP_GESTURE,
            (seq and 0xFF).toByte(),
            (gestureId and 0xFF).toByte(),
            (arg0 and 0xFF).toByte(),
            (arg1 and 0xFF).toByte()
        )

    /** Packs 18-byte little-endian frame matching Python struct '<BBBBhhbbhHHBB'. */
    fun buildTpFrame(
        seq: Int,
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
    ): ByteArray {
        val buf = ByteBuffer.allocate(18).order(ByteOrder.LITTLE_ENDIAN)
        buf.put(CMD_TP_FRAME)
        buf.put((seq and 0xFF).toByte())
        buf.put((flags and 0xFF).toByte())
        buf.put((nFingers and 0xFF).toByte())
        buf.putShort(dx.coerceIn(-32767, 32767).toShort())
        buf.putShort(dy.coerceIn(-32767, 32767).toShort())
        buf.put(sx.coerceIn(-127, 127).toByte())
        buf.put(sy.coerceIn(-127, 127).toByte())
        buf.putShort(pinch.coerceIn(-32767, 32767).toShort())
        buf.putShort(x0.coerceIn(0, 65535).toShort())
        buf.putShort(y0.coerceIn(0, 65535).toShort())
        buf.put((speedU8 and 0xFF).toByte())
        buf.put((angleQ8 and 0xFF).toByte())
        return buf.array()
    }

    fun decodeAscii(data: ByteArray, offset: Int, length: Int): String {
        if (offset >= data.size || length <= 0) return ""
        val end = (offset + length).coerceAtMost(data.size)
        val sb = StringBuilder(end - offset)
        for (i in offset until end) {
            val b = data[i].toInt() and 0xFF
            if (b == 0) break
            if (b in 0x20..0x7E) sb.append(b.toChar())
        }
        return sb.toString().trim()
    }

    fun buildMicHeader(seq: Int, out: ByteArray) {
        out[0] = MIC_MAGIC_0
        out[1] = MIC_MAGIC_1
        out[2] = (seq and 0xFF).toByte()
        out[3] = ((seq ushr 8) and 0xFF).toByte()
    }
}

data class BridgeState(
    val online: Boolean = false,
    val hostIp: String = Protocol.DEFAULT_HOST_IP,
    val sectionName: String = "ANTIGRAVITY",
    val slotCount: Int = 6,
    val activeSlot: Int = 0,
    val slots: List<String> = List(Protocol.MAX_SLOTS) { "CHAT ${it + 1}" },
    val agentWorking: Boolean = false,
    val hasDraftText: Boolean = false,
    val ttsState: Int = Protocol.TTS_STATE_IDLE,
    val ttsOutputMode: Int = Protocol.TTS_OUT_WATCH,
    val ttsVoiceIdx: Int = 0,
    val ttsToneIdx: Int = 0,
    val tpCursorMode: Int = Protocol.TP_CMODE_IDLE,
    val tpFlags: Int = 0,
    val tpAngleDegU8: Int = 0,
    val tpTargetType: Int = 0,
    val tpPulseSeq: Int = 0,
    val tpLabel: String = "",
    val lastRxMs: Long = 0L
)
