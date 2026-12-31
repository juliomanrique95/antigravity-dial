package com.antigravity.watchdial

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.audiofx.LoudnessEnhancer
import android.os.SystemClock
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.SocketTimeoutException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tanh

class TtsDownlink(
    context: Context,
    initialVolumePct: Int = 90,
    initialTonePreset: Int = 0
) {
    private val tag = "AgyTtsDownlink"

    companion object {
        const val TONE_NATURAL = 0
        const val TONE_GRAVE = 1
        const val TONE_SUAVE = 2
        const val TONE_CLARA = 3
        const val TONE_COUNT = 4
    }

    private class BiquadCoeffs(
        val b0: Float,
        val b1: Float,
        val b2: Float,
        val a1: Float,
        val a2: Float
    )

    private class BiquadState {
        var z1 = 0f
        var z2 = 0f

        fun reset() {
            z1 = 0f
            z2 = 0f
        }

        fun process(x: Float, c: BiquadCoeffs): Float {
            val y = c.b0 * x + z1
            z1 = c.b1 * x - c.a1 * y + z2
            z2 = c.b2 * x - c.a2 * y
            return y
        }
    }

    private class EqPresetCoeffs(
        val lowShelf: BiquadCoeffs,
        val peak: BiquadCoeffs,
        val highShelf: BiquadCoeffs
    )

    private val eqPresets: Array<EqPresetCoeffs> = arrayOf(
        // 0 = NATURAL
        EqPresetCoeffs(
            lowShelf = makeLowShelf(Protocol.SAMPLE_RATE_HZ, 250f, 2.5f, 1.0f),
            peak = makePeak(Protocol.SAMPLE_RATE_HZ, 2600f, -2.0f, 1.1f),
            highShelf = makeHighShelf(Protocol.SAMPLE_RATE_HZ, 5200f, -1.5f, 1.0f)
        ),
        // 1 = GRAVE
        EqPresetCoeffs(
            lowShelf = makeLowShelf(Protocol.SAMPLE_RATE_HZ, 230f, 5.0f, 1.0f),
            peak = makePeak(Protocol.SAMPLE_RATE_HZ, 2800f, -4.0f, 1.1f),
            highShelf = makeHighShelf(Protocol.SAMPLE_RATE_HZ, 4400f, -4.0f, 1.0f)
        ),
        // 2 = SUAVE
        EqPresetCoeffs(
            lowShelf = makeLowShelf(Protocol.SAMPLE_RATE_HZ, 240f, 3.0f, 1.0f),
            peak = makePeak(Protocol.SAMPLE_RATE_HZ, 2500f, -5.0f, 1.0f),
            highShelf = makeHighShelf(Protocol.SAMPLE_RATE_HZ, 4800f, -3.5f, 1.0f)
        ),
        // 3 = CLARA
        EqPresetCoeffs(
            lowShelf = makeLowShelf(Protocol.SAMPLE_RATE_HZ, 240f, 1.0f, 1.0f),
            peak = makePeak(Protocol.SAMPLE_RATE_HZ, 2600f, 0.0f, 1.0f),
            highShelf = makeHighShelf(Protocol.SAMPLE_RATE_HZ, 3800f, 1.8f, 1.0f)
        )
    )

    private val audioManager = context.applicationContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val audioAttrs: AudioAttributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()
    private val focusRequest: AudioFocusRequest = AudioFocusRequest.Builder(
        AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK
    )
        .setAudioAttributes(audioAttrs)
        .setOnAudioFocusChangeListener { }
        .build()

    private val running = AtomicBoolean(false)
    private val hasAudioFocus = AtomicBoolean(false)
    private val volumePct = AtomicInteger(initialVolumePct.coerceIn(0, 100))
    private val tonePreset = AtomicInteger(initialTonePreset.coerceIn(0, TONE_COUNT - 1))

    @Volatile
    private var activeEq: EqPresetCoeffs = eqPresets[tonePreset.get()]

    val levelPct = AtomicInteger(0)
    val streaming = AtomicBoolean(false)

    private val trackLock = Any()

    @Volatile
    private var savedMusicVolume: Int = -1

    @Volatile
    private var socket: DatagramSocket? = null

    @Volatile
    private var audioTrack: AudioTrack? = null

    @Volatile
    private var loudnessEnhancer: LoudnessEnhancer? = null

    private var rxThread: Thread? = null

    fun getVolume(): Int = volumePct.get()

    fun setVolume(pct: Int) {
        val clamped = pct.coerceIn(0, 100)
        volumePct.set(clamped)
        applySystemAndEffectVolume(clamped, updateSystemStream = true)
    }

    fun getTonePreset(): Int = tonePreset.get()

    fun setTonePreset(idx: Int) {
        val clamped = idx.coerceIn(0, TONE_COUNT - 1)
        tonePreset.set(clamped)
        activeEq = eqPresets[clamped]
        Log.i(tag, "Tone preset -> $clamped")
    }

    fun start() {
        if (!running.compareAndSet(false, true)) return
        if (savedMusicVolume < 0) {
            savedMusicVolume = try {
                audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
            } catch (e: Exception) {
                Log.w(tag, "Unable to read STREAM_MUSIC volume: ${e.message}")
                -1
            }
        }
        val sock = try {
            DatagramSocket(null).apply {
                reuseAddress = true
                soTimeout = 200
                receiveBufferSize = 64 * 1024
                bind(InetSocketAddress(Protocol.TTS_PORT))
            }
        } catch (e: Exception) {
            Log.e(tag, "Failed to bind UDP ${Protocol.TTS_PORT}: ${e.message}")
            running.set(false)
            return
        }
        socket = sock
        rxThread = Thread({ rxLoop(sock) }, "agy-tts-rx").apply {
            isDaemon = true
            priority = Thread.MAX_PRIORITY - 1
            start()
        }
        Log.i(tag, "TTS downlink listening on UDP 0.0.0.0:${Protocol.TTS_PORT} (vol=${volumePct.get()}%, tone=${tonePreset.get()}, savedMusic=$savedMusicVolume)")
    }

    fun stop() {
        if (!running.compareAndSet(true, false)) return
        streaming.set(false)
        levelPct.set(0)
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        socket = null
        releaseTrack()
        val prev = savedMusicVolume
        savedMusicVolume = -1
        if (prev >= 0) {
            try {
                audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, prev, 0)
                Log.i(tag, "Restored STREAM_MUSIC volume to $prev")
            } catch (e: Exception) {
                Log.w(tag, "Failed to restore STREAM_MUSIC volume: ${e.message}")
            }
        }
        rxThread = null
    }

    private fun applySystemAndEffectVolume(pct: Int, updateSystemStream: Boolean) {
        val trackGain = if (pct <= 0) 0f else (0.28f + 0.72f * (pct / 100f)).coerceIn(0f, 1f)
        try {
            audioTrack?.setVolume(trackGain)
        } catch (_: Exception) {
        }

        if (updateSystemStream && pct > 0) {
            try {
                val maxVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                val targetIdx = if (pct >= 75) {
                    maxVol
                } else {
                    val minTarget = 3.coerceAtMost(maxVol)
                    val span = (maxVol - minTarget).coerceAtLeast(0)
                    (minTarget + ((pct - 1) / 74f * span).roundToInt()).coerceIn(minTarget, maxVol)
                }
                audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, targetIdx, 0)
                Log.i(tag, "STREAM_MUSIC volume -> $targetIdx/$maxVol (pct=$pct%)")
            } catch (e: Exception) {
                Log.w(tag, "Failed to set STREAM_MUSIC volume: ${e.message}")
            }
        }

        // Moderate LoudnessEnhancer (max +5 dB = 500 mB to avoid metallic/walkie-talkie distortion)
        val targetGainMb = if (pct <= 35) {
            0
        } else {
            ((pct - 35) / 65f * 500f).roundToInt().coerceIn(0, 500)
        }
        try {
            loudnessEnhancer?.setTargetGain(targetGainMb)
        } catch (e: Exception) {
            Log.w(tag, "Failed to set LoudnessEnhancer gain ($targetGainMb mB): ${e.message}")
        }
    }

    private fun requestFocusIfNeeded() {
        if (hasAudioFocus.get()) return
        try {
            val res = audioManager.requestAudioFocus(focusRequest)
            if (res == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                hasAudioFocus.set(true)
            }
        } catch (e: Exception) {
            Log.w(tag, "AudioFocus request failed: ${e.message}")
        }
    }

    private fun abandonFocusIfHeld() {
        if (!hasAudioFocus.compareAndSet(true, false)) return
        try {
            audioManager.abandonAudioFocusRequest(focusRequest)
        } catch (_: Exception) {
        }
    }

    private fun ensureTrack(): AudioTrack? = synchronized(trackLock) {
        audioTrack?.let {
            if (it.state == AudioTrack.STATE_INITIALIZED) return it
        }
        val minBytes = AudioTrack.getMinBufferSize(
            Protocol.SAMPLE_RATE_HZ,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(Protocol.FRAME_SAMPLES * 2 * 4)

        val track = AudioTrack.Builder()
            .setAudioAttributes(audioAttrs)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(Protocol.SAMPLE_RATE_HZ)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(minBytes.coerceAtLeast(Protocol.FRAME_SAMPLES * 2 * 6))
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()

        if (track.state != AudioTrack.STATE_INITIALIZED) {
            track.release()
            return null
        }

        requestFocusIfNeeded()
        val pct = volumePct.get()
        val trackGain = if (pct <= 0) 0f else (0.28f + 0.72f * (pct / 100f)).coerceIn(0f, 1f)
        track.setVolume(trackGain)
        track.play()
        audioTrack = track

        try {
            val enhancer = LoudnessEnhancer(track.audioSessionId)
            enhancer.enabled = true
            loudnessEnhancer = enhancer
            applySystemAndEffectVolume(pct, updateSystemStream = false)
            Log.i(tag, "LoudnessEnhancer attached on session=${track.audioSessionId} (max +5 dB)")
        } catch (e: Exception) {
            Log.w(tag, "LoudnessEnhancer unavailable: ${e.message}")
            loudnessEnhancer = null
        }

        return track
    }

    private fun releaseTrack() = synchronized(trackLock) {
        val e = loudnessEnhancer
        loudnessEnhancer = null
        if (e != null) {
            try {
                e.enabled = false
                e.release()
            } catch (_: Exception) {
            }
        }
        val t = audioTrack
        audioTrack = null
        if (t != null) {
            try {
                t.pause()
                t.flush()
                t.stop()
            } catch (_: Exception) {
            }
            try {
                t.release()
            } catch (_: Exception) {
            }
        }
        abandonFocusIfHeld()
    }

    /** Transparent soft-knee limiter above 0.88; linear passthrough below 0.88. */
    private fun softKneeLimit(x: Float): Float {
        val ax = abs(x)
        if (ax <= 0.88f) return x
        val excess = ax - 0.88f
        val limited = 0.88f + 0.10f * tanh((excess / 0.10f).toDouble()).toFloat()
        return if (x >= 0f) limited else -limited
    }

    private fun rxLoop(sock: DatagramSocket) {
        val buf = ByteArray(1500)
        val processed = ByteArray(1500)
        val silence = ByteArray(Protocol.FRAME_SAMPLES * 2)
        val stLow = BiquadState()
        val stPeak = BiquadState()
        val stHigh = BiquadState()
        var lastPktMs = 0L

        while (running.get() && !sock.isClosed) {
            try {
                val dp = DatagramPacket(buf, buf.size)
                sock.receive(dp)
                if (dp.length < 8) continue
                val off = dp.offset
                if (buf[off] != Protocol.TTS_MAGIC_0 || buf[off + 1] != Protocol.TTS_MAGIC_1) {
                    continue
                }
                val rateCode = buf[off + 4].toInt() and 0xFF
                if (rateCode != 0) continue
                val flags = buf[off + 5].toInt() and 0xFF
                val pcmOff = off + 6
                val pcmLen = ((dp.length - 6) and 0x7FFE).coerceAtMost(processed.size and 0x7FFE)
                if (pcmLen <= 0) continue

                val isStart = (flags and 0x01) != 0
                val wasStreaming = streaming.get()
                val track = ensureTrack() ?: continue
                if (isStart || !wasStreaming) {
                    stLow.reset()
                    stPeak.reset()
                    stHigh.reset()
                    requestFocusIfNeeded()
                    applySystemAndEffectVolume(volumePct.get(), updateSystemStream = true)
                    if (isStart) {
                        try {
                            track.flush()
                            track.play()
                        } catch (_: Exception) {
                        }
                    }
                    streaming.set(true)
                }

                // Snapshot EQ coefficients (instant swap mid-sentence, zero allocs per sample)
                val eq = activeEq
                val pct = volumePct.get()
                val v = pct / 100f
                val linearGain = if (v <= 0f) 0f else (0.95f + v * 0.40f) // max 1.35x clean gain

                var sumSq = 0.0
                var i = pcmOff
                var outIdx = 0
                val end = pcmOff + pcmLen
                while (i + 1 < end) {
                    val lo = buf[i].toInt() and 0xFF
                    val hi = buf[i + 1].toInt()
                    val s = (hi shl 8) or lo
                    sumSq += (s * s).toDouble()

                    val x = s / 32768f
                    var y = stLow.process(x, eq.lowShelf)
                    y = stPeak.process(y, eq.peak)
                    y = stHigh.process(y, eq.highShelf)
                    val outF = softKneeLimit(y * linearGain)
                    val outS = (outF * 32767f).roundToInt().coerceIn(-32768, 32767)
                    processed[outIdx] = (outS and 0xFF).toByte()
                    processed[outIdx + 1] = ((outS ushr 8) and 0xFF).toByte()

                    i += 2
                    outIdx += 2
                }
                val rms = sqrt(sumSq / (pcmLen / 2).coerceAtLeast(1))
                levelPct.set(((rms / 4500.0) * 100.0).toInt().coerceIn(0, 100))

                track.write(processed, 0, pcmLen)
                lastPktMs = SystemClock.elapsedRealtime()
                streaming.set(true)

                if ((flags and 0x02) != 0) {
                    track.write(silence, 0, silence.size)
                    streaming.set(false)
                    levelPct.set(0)
                    abandonFocusIfHeld()
                }
            } catch (_: SocketTimeoutException) {
                if (streaming.get() && lastPktMs > 0L && (SystemClock.elapsedRealtime() - lastPktMs) > 300L) {
                    streaming.set(false)
                    levelPct.set(0)
                    try {
                        audioTrack?.write(silence, 0, silence.size)
                    } catch (_: Exception) {
                    }
                    abandonFocusIfHeld()
                }
            } catch (e: Exception) {
                if (running.get()) {
                    Log.w(tag, "TTS rx error: ${e.message}")
                }
            }
        }
        releaseTrack()
    }

    // RBJ Audio EQ Cookbook 2nd-order filter coefficient generators
    private fun makeLowShelf(fs: Int, f0: Float, dbGain: Float, slope: Float): BiquadCoeffs {
        val a = 10.0.pow(dbGain / 40.0)
        val w0 = 2.0 * PI * f0 / fs
        val cosW = cos(w0)
        val sinW = sin(w0)
        val sqrtA = sqrt(a)
        val alpha = sinW / 2.0 * sqrt((a + 1.0 / a) * (1.0 / slope - 1.0) + 2.0)

        val b0 = a * ((a + 1.0) - (a - 1.0) * cosW + 2.0 * sqrtA * alpha)
        val b1 = 2.0 * a * ((a - 1.0) - (a + 1.0) * cosW)
        val b2 = a * ((a + 1.0) - (a - 1.0) * cosW - 2.0 * sqrtA * alpha)
        val a0 = (a + 1.0) + (a - 1.0) * cosW + 2.0 * sqrtA * alpha
        val a1 = -2.0 * ((a - 1.0) + (a + 1.0) * cosW)
        val a2 = (a + 1.0) + (a - 1.0) * cosW - 2.0 * sqrtA * alpha
        return BiquadCoeffs((b0 / a0).toFloat(), (b1 / a0).toFloat(), (b2 / a0).toFloat(), (a1 / a0).toFloat(), (a2 / a0).toFloat())
    }

    private fun makeHighShelf(fs: Int, f0: Float, dbGain: Float, slope: Float): BiquadCoeffs {
        val a = 10.0.pow(dbGain / 40.0)
        val w0 = 2.0 * PI * f0 / fs
        val cosW = cos(w0)
        val sinW = sin(w0)
        val sqrtA = sqrt(a)
        val alpha = sinW / 2.0 * sqrt((a + 1.0 / a) * (1.0 / slope - 1.0) + 2.0)

        val b0 = a * ((a + 1.0) + (a - 1.0) * cosW + 2.0 * sqrtA * alpha)
        val b1 = -2.0 * a * ((a - 1.0) + (a + 1.0) * cosW)
        val b2 = a * ((a + 1.0) + (a - 1.0) * cosW - 2.0 * sqrtA * alpha)
        val a0 = (a + 1.0) - (a - 1.0) * cosW + 2.0 * sqrtA * alpha
        val a1 = 2.0 * ((a - 1.0) - (a + 1.0) * cosW)
        val a2 = (a + 1.0) - (a - 1.0) * cosW - 2.0 * sqrtA * alpha
        return BiquadCoeffs((b0 / a0).toFloat(), (b1 / a0).toFloat(), (b2 / a0).toFloat(), (a1 / a0).toFloat(), (a2 / a0).toFloat())
    }

    private fun makePeak(fs: Int, f0: Float, dbGain: Float, q: Float): BiquadCoeffs {
        val a = 10.0.pow(dbGain / 40.0)
        val w0 = 2.0 * PI * f0 / fs
        val cosW = cos(w0)
        val alpha = sin(w0) / (2.0 * q)

        val b0 = 1.0 + alpha * a
        val b1 = -2.0 * cosW
        val b2 = 1.0 - alpha * a
        val a0 = 1.0 + alpha / a
        val a1 = -2.0 * cosW
        val a2 = 1.0 - alpha / a
        return BiquadCoeffs((b0 / a0).toFloat(), (b1 / a0).toFloat(), (b2 / a0).toFloat(), (a1 / a0).toFloat(), (a2 / a0).toFloat())
    }
}
