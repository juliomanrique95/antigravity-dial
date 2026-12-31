package com.antigravity.watchdial

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.SweepGradient
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.AttributeSet
import android.view.HapticFeedbackConstants
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

class WatchConsoleView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    enum class RecState { IDLE, ACTIVE, PAUSED }
    enum class BezelMode { SCROLL, CHATS }
    private enum class OverlayMode { NONE, VOLUME, TRACKPAD }
    private enum class HitZone {
        NONE,
        BTN_REC, BTN_SEND, BTN_STOP,
        BTN_TRACKPAD, BTN_BEZEL_MODE, BTN_TTS,
        DIAL_RIM,
        VOL_ARC, VOL_CENTER, VOL_VOICE, VOL_TONE, VOL_OUTPUT, VOL_SCRIM,
        TP_CLOSE, TP_MODE_MAG, TP_MODE_MAN, TP_MODE_AIR,
        TP_AIR_SENS, TP_AIR_PRESET, TP_PAD
    }

    interface Callbacks {
        fun onEnsureMicPermissionAndStart(): Boolean
        fun onSetMicMuted(muted: Boolean)
        fun onStopMic()
        fun onBatteryPct(): Int
        fun onWatchIp(): String
        fun onMicLevelPct(): Int
        fun onTtsLevelPct(): Int
        fun onTtsStreaming(): Boolean
        fun onVolumeGet(): Int
        fun onVolumeSet(pct: Int, persist: Boolean)
        fun onToneGet(): Int
        fun onToneCycle(): Int
        fun onSelectSlot(slot: Int)
        fun onSwitchProject(direction: Int)
        fun onStopAgent()
        fun onSendKeyCombo(mod: Int, hidCode: Int)
        fun onSendKeyComboDelayed(mod: Int, hidCode: Int, delayMs: Long)
        fun onTtsToggle()
        fun onTtsCycleVoice()
        fun onTtsCycleOutput()
        fun onTpMode(active: Boolean, submode: Int)
        fun onTpFrame(
            flags: Int, nFingers: Int, dx: Int, dy: Int,
            sx: Int, sy: Int, pinch: Int, x0: Int, y0: Int,
            speedU8: Int, angleQ8: Int
        )
        fun onTpGesture(gestureId: Int)
        fun onAirMouseSupported(): Boolean
        fun onAirMouseStart(): Boolean
        fun onAirMouseStop()
        fun onAirMouseSetClutch(paused: Boolean)
        fun onAirMouseSetDragging(dragging: Boolean)
        fun onAirMouseTapFreeze(durationMs: Long)
        fun onAirMouseZeroBias()
        fun onAirMouseCycleSens(): Float
        fun onAirMouseGetSens(): Float
        fun onAirMouseCyclePreset(): WatchAirMouse.OrientationPreset
        fun onAirMouseGetPreset(): WatchAirMouse.OrientationPreset
        fun onOpenEditIpDialog()
        fun onReconnectNow()
    }

    var callbacks: Callbacks? = null

    // Virtual 480x480 circular OLED space (zero text anywhere in UI)
    private val vSize = 480f
    private val cx = 240f
    private val cy = 240f
    private val dialRadius = 228f

    // Main console geometry (giant icons, strictly inside r_inner_ring = 224)
    private val recCx = 240f
    private val recCy = 194f
    private val recR = 80f

    private val stopCx = 82f
    private val stopCy = 194f
    private val stopR = 42f

    private val sendCx = 398f
    private val sendCy = 194f
    private val sendR = 42f

    private val tpBtnCx = 114f
    private val tpBtnCy = 336f
    private val tpBtnR = 46f

    private val bezelBtnCx = 240f
    private val bezelBtnCy = 378f
    private val bezelBtnR = 46f

    private val ttsCx = 366f
    private val ttsCy = 336f
    private val ttsR = 46f

    // Volume overlay geometry (240° arc + 3 symbolic bottom buttons, zero overlap)
    private val volArcRadius = 164f
    private val volCenterR = 74f
    private val volVoiceCx = 140f
    private val volVoiceCy = 386f
    private val volToneCx = 240f
    private val volToneCy = 404f
    private val volOutputCx = 340f
    private val volOutputCy = 386f
    private val volBtnR = 35f

    // Trackpad + Air Mouse overlay geometry (100% symbolic)
    private val tpCloseCx = 240f
    private val tpCloseCy = 64f
    private val tpCloseR = 34f

    private val tpModeMagCx = 140f
    private val tpModeMagCy = 382f
    private val tpModeManCx = 240f
    private val tpModeManCy = 396f
    private val tpModeAirCx = 340f
    private val tpModeAirCy = 382f
    private val tpModeBtnR = 36f

    private val tpAirSensCx = 84f
    private val tpAirSensCy = 260f
    private val tpAirPresetCx = 396f
    private val tpAirPresetCy = 260f
    private val tpAirSideR = 32f

    // Palette
    private val colBase = Color.parseColor("#060A13")
    private val colSurface = Color.parseColor("#111827")
    private val colSurfaceAlt = Color.parseColor("#131B2E")
    private val colBorder = Color.parseColor("#26354D")
    private val colRingTrack = Color.parseColor("#182235")
    private val colOfflineRing = Color.argb(135, 180, 83, 9)
    private val colText = Color.parseColor("#F8FAFC")
    private val colDim = Color.parseColor("#94A3B8")
    private val colDotDim = Color.parseColor("#475569")

    private val colCyan = Color.parseColor("#38BDF8")
    private val colCyanDark = Color.parseColor("#1E3A5F")
    private val colPurple = Color.parseColor("#A855F7")
    private val colPurpleFill = Color.parseColor("#5B21B6")
    private val colPurpleDark = Color.parseColor("#3B0764")
    private val colRed = Color.parseColor("#DC2626")
    private val colRedWave = Color.parseColor("#EF4444")
    private val colRedLight = Color.parseColor("#FCA5A5")
    private val colRedDark = Color.parseColor("#7F1D1D")
    private val colRedRim = Color.parseColor("#F87171")
    private val colAmber = Color.parseColor("#B45309")
    private val colAmberBtn = Color.parseColor("#D97706")
    private val colAmberLight = Color.parseColor("#FCD34D")
    private val colGreen = Color.parseColor("#059669")
    private val colGreenLight = Color.parseColor("#34D399")
    private val colViolet = Color.parseColor("#A78BFA")
    private val colTeal = Color.parseColor("#2DD4BF")
    private val colEqPeak = Color.parseColor("#FEF08A")

    // Aurora halo resources (zero allocation in onDraw)
    private val waveSamples = 72
    private val cosTable = FloatArray(waveSamples)
    private val sinTable = FloatArray(waveSamples)
    private val auroraPath = Path()
    private val auroraMatrix = Matrix()
    private val auroraShader: SweepGradient = SweepGradient(
        recCx, recCy,
        intArrayOf(
            Color.parseColor("#22D3EE"),
            Color.parseColor("#38BDF8"),
            Color.parseColor("#3B82F6"),
            Color.parseColor("#6366F1"),
            Color.parseColor("#A855F7"),
            Color.parseColor("#EC4899"),
            Color.parseColor("#22D3EE")
        ),
        floatArrayOf(0f, 0.16f, 0.34f, 0.52f, 0.70f, 0.86f, 1f)
    )
    private val auroraGlowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        strokeWidth = 11f
        shader = auroraShader
    }
    private val auroraWavePaints = arrayOf(
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeJoin = Paint.Join.ROUND
            strokeWidth = 3.6f
            alpha = 240
            shader = auroraShader
        },
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeJoin = Paint.Join.ROUND
            strokeWidth = 3.0f
            alpha = 185
            shader = auroraShader
        },
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeJoin = Paint.Join.ROUND
            strokeWidth = 2.6f
            alpha = 140
            shader = auroraShader
        }
    )

    private val recFillIdle = RadialGradient(
        recCx, recCy - 14f, 88f,
        Color.parseColor("#112642"),
        Color.parseColor("#0A1424"),
        Shader.TileMode.CLAMP
    )
    private val recFillActive = RadialGradient(
        recCx, recCy - 14f, 88f,
        Color.parseColor("#DC2626"),
        Color.parseColor("#7F1D1D"),
        Shader.TileMode.CLAMP
    )
    private val recFillPaused = RadialGradient(
        recCx, recCy - 14f, 88f,
        Color.parseColor("#D97706"),
        Color.parseColor("#78350F"),
        Shader.TileMode.CLAMP
    )

    private val eqWeights = floatArrayOf(0.55f, 0.85f, 1.0f, 0.80f, 0.50f)
    private val eqPhases = floatArrayOf(0.0f, 1.2f, 2.3f, 3.5f, 4.7f)

    // Reusable drawing primitives (no TextPaint — strictly 100% symbolic)
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val shaderFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val tmpRect = RectF()
    private val tmpPath = Path()

    // Scale mapping screen <-> virtual 480x480
    private var viewScale = 1f
    private var offsetX = 0f
    private var offsetY = 0f

    // Runtime state
    private var bridgeState = BridgeState()
    private var recState = RecState.IDLE
    private var localHasDraft = false
    private var sendHideGraceUntilMs = 0L
    private var prevPcDraft = false
    private var overlay = OverlayMode.NONE

    private var sendFlashUntilMs = 0L
    private var deleteFlashUntilMs = 0L
    private var airCalibFlashUntilMs = 0L

    // Bezel / Crown state machine (default: SCROLL)
    private var bezelMode = BezelMode.SCROLL
    private var bezelBtnHeld = false
    private var bezelRotatedWhileHeld = false
    private var bezelScrollFlashUntilMs = 0L
    private var bezelScrollFlashDir = 0
    private var dialPreviewSlot = 0
    private var dialEngaged = false
    private var dialDragDeg = 0f
    private var dialLastDeg = 0f
    private var dialMovedDeg = 0f
    private var bezelAccum = 0f

    private val handler = Handler(Looper.getMainLooper())
    private val bezelCommitRunnable = Runnable {
        if (dialEngaged && overlay == OverlayMode.NONE) {
            dialEngaged = false
            localHasDraft = false
            callbacks?.onSelectSlot(dialPreviewSlot)
            invalidate()
        }
    }
    private val bezelAutoRevertRunnable = Runnable {
        if (bezelMode == BezelMode.CHATS && !bezelBtnHeld && !dialEngaged) {
            bezelMode = BezelMode.SCROLL
            invalidate()
        }
    }

    // Volume overlay state
    private var volPrevNonZero = 90
    private val volAutoHideRunnable = Runnable {
        if (overlay == OverlayMode.VOLUME) {
            overlay = OverlayMode.NONE
            invalidate()
        }
    }

    // Touch state
    private var activeZone = HitZone.NONE
    private var pressedZone = HitZone.NONE
    private var longPressFired = false
    private var touchDownX = 0f
    private var touchDownY = 0f
    private val longPressRunnable = Runnable {
        when (activeZone) {
            HitZone.BTN_REC -> if (recState == RecState.PAUSED) {
                longPressFired = true
                hapticStrong()
                recState = RecState.IDLE
                localHasDraft = false
                sendHideGraceUntilMs = SystemClock.elapsedRealtime() + 1500L
                deleteFlashUntilMs = SystemClock.elapsedRealtime() + 900L
                callbacks?.onStopMic()
                callbacks?.onSendKeyCombo(Protocol.MOD_CTRL, Protocol.KEY_A)
                callbacks?.onSendKeyComboDelayed(Protocol.MOD_NONE, Protocol.KEY_BACKSPACE, 70L)
                invalidate()
            }
            HitZone.BTN_STOP -> {
                longPressFired = true
                hapticStrong()
                if (recState != RecState.IDLE) {
                    recState = RecState.IDLE
                    callbacks?.onStopMic()
                }
                callbacks?.onSendKeyCombo(Protocol.MOD_CTRL, Protocol.KEY_C)
                invalidate()
            }
            HitZone.BTN_TTS -> {
                longPressFired = true
                hapticStrong()
                openVolumeOverlay()
            }
            HitZone.BTN_TRACKPAD -> {
                // Discreet backup IP dialog (no visible settings button or text)
                longPressFired = true
                hapticStrong()
                callbacks?.onOpenEditIpDialog()
            }
            else -> Unit
        }
    }

    // Trackpad + Air Mouse state (0=MAGNETIC, 1=MANUAL, 2=AIR MOUSE)
    private var tpSubmode = 0
    private var tpPrevCount = 0
    private var tpId0 = -1
    private var tpPrevX0 = 0f
    private var tpPrevY0 = 0f
    private var tpDownX0 = 0f
    private var tpDownY0 = 0f
    private var tpDownMs = 0L
    private var tpLastMoveMs = 0L
    private var tpTravel1F = 0f
    private var tpHad2F = false
    private var tpLastTapUpMs = 0L
    private var tpDragging = false
    private var tp2fPrevCx = 0f
    private var tp2fPrevCy = 0f
    private var tp2fPrevDist = 0f
    private var tp2fTravelC = 0f
    private var tp2fTravelP = 0f
    private val tpPoints = ArrayList<Pair<Float, Float>>(2)

    @Volatile
    private var airReticleX = 0f
    @Volatile
    private var airReticleY = 0f
    private var airClutchActive = false
    private var airDragging = false
    private var airPresetLongFired = false

    private val tpDragRunnable = Runnable {
        if (overlay != OverlayMode.TRACKPAD) return@Runnable
        if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            if (tpPrevCount >= 2 && !airDragging) {
                airDragging = true
                hapticTick()
                callbacks?.onAirMouseSetClutch(false)
                callbacks?.onAirMouseSetDragging(true)
                callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_START)
                invalidate()
            } else if (tpPrevCount == 1 && !tpHad2F && !airClutchActive) {
                airClutchActive = true
                hapticTick()
                callbacks?.onAirMouseSetClutch(true)
                invalidate()
            }
        } else if (tpPrevCount == 1 && !tpHad2F && tpTravel1F < 12f && !tpDragging) {
            tpDragging = true
            hapticTick()
            callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_START)
            invalidate()
        }
    }
    private val airPresetLongRunnable = Runnable {
        if (overlay == OverlayMode.TRACKPAD && activeZone == HitZone.TP_AIR_PRESET) {
            airPresetLongFired = true
            hapticStrong()
            callbacks?.onAirMouseZeroBias()
            airCalibFlashUntilMs = SystemClock.elapsedRealtime() + 650L
            invalidate()
        }
    }

    // Animation loop
    private var waveTime = 0f
    private var smoothedMicLvl = 0f
    private var lastAnimTickMs = 0L
    private val vibrator: Vibrator? = run {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }
    }

    private val animTick = object : Runnable {
        override fun run() {
            val now = SystemClock.elapsedRealtime()
            val dtS = if (lastAnimTickMs == 0L) 0.05f else ((now - lastAnimTickMs) / 1000f).coerceIn(0.01f, 0.2f)
            lastAnimTickMs = now
            var needRedraw = false

            if (sendFlashUntilMs > 0L && now >= sendFlashUntilMs) {
                sendFlashUntilMs = 0L
                needRedraw = true
            }
            if (deleteFlashUntilMs > 0L && now >= deleteFlashUntilMs) {
                deleteFlashUntilMs = 0L
                needRedraw = true
            }
            if (airCalibFlashUntilMs > 0L && now >= airCalibFlashUntilMs) {
                airCalibFlashUntilMs = 0L
                needRedraw = true
            }
            if (bezelScrollFlashUntilMs > 0L && now >= bezelScrollFlashUntilMs) {
                bezelScrollFlashUntilMs = 0L
                bezelScrollFlashDir = 0
                needRedraw = true
            }

            if (overlay == OverlayMode.NONE) {
                when (recState) {
                    RecState.ACTIVE -> {
                        val rawNorm = (callbacks?.onMicLevelPct() ?: 0) / 100f
                        smoothedMicLvl = if (rawNorm > smoothedMicLvl) {
                            0.70f * rawNorm + 0.30f * smoothedMicLvl
                        } else {
                            0.82f * smoothedMicLvl + 0.18f * rawNorm
                        }
                        waveTime += dtS * 3.1f
                        needRedraw = true
                    }
                    RecState.IDLE -> {
                        smoothedMicLvl *= 0.85f
                        waveTime += dtS * 0.65f
                        needRedraw = true
                    }
                    RecState.PAUSED -> {
                        smoothedMicLvl *= 0.80f
                    }
                }
            }

            if (callbacks?.onTtsStreaming() == true || bridgeState.ttsState == Protocol.TTS_STATE_LOADING) {
                waveTime += dtS * 2.0f
                needRedraw = true
            }

            if (needRedraw) invalidate()

            val delayMs = when {
                overlay == OverlayMode.TRACKPAD -> 100L
                recState == RecState.ACTIVE || callbacks?.onTtsStreaming() == true -> 28L
                recState == RecState.PAUSED -> 140L
                else -> 65L
            }
            handler.postDelayed(this, delayMs)
        }
    }

    init {
        isFocusable = true
        isFocusableInTouchMode = true
        isClickable = true
        for (i in 0 until waveSamples) {
            val theta = (2.0 * PI * i) / waveSamples
            cosTable[i] = cos(theta).toFloat()
            sinTable[i] = sin(theta).toFloat()
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        requestFocus()
        lastAnimTickMs = 0L
        handler.post(animTick)
    }

    override fun onDetachedFromWindow() {
        handler.removeCallbacksAndMessages(null)
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        val side = min(w, h).toFloat()
        viewScale = (side / vSize).coerceAtLeast(0.1f)
        offsetX = (w - vSize * viewScale) * 0.5f
        offsetY = (h - vSize * viewScale) * 0.5f
    }

    fun getRecState(): RecState = recState

    fun isTrackpadOpen(): Boolean = overlay == OverlayMode.TRACKPAD

    fun setAirReticle(normX: Float, normY: Float) {
        airReticleX = normX.coerceIn(-1f, 1f)
        airReticleY = normY.coerceIn(-1f, 1f)
        if (overlay == OverlayMode.TRACKPAD && tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            invalidate()
        }
    }

    fun onActivityPaused() {
        if (overlay == OverlayMode.TRACKPAD) {
            closeTrackpad()
        } else {
            callbacks?.onAirMouseStop()
        }
        if (recState != RecState.IDLE) {
            recState = RecState.IDLE
            localHasDraft = false
        }
        bezelBtnHeld = false
        bezelRotatedWhileHeld = false
        handler.removeCallbacks(longPressRunnable)
        handler.removeCallbacks(tpDragRunnable)
        handler.removeCallbacks(airPresetLongRunnable)
        handler.removeCallbacks(bezelCommitRunnable)
        handler.removeCallbacks(bezelAutoRevertRunnable)
        handler.removeCallbacks(volAutoHideRunnable)
    }

    fun closeOverlaysOnPause() = onActivityPaused()

    fun setRecActiveFromPermissionGranted() {
        recState = RecState.ACTIVE
        localHasDraft = true
        sendHideGraceUntilMs = 0L
        // audioStreaming=true was already sent in MainActivity before this call
        callbacks?.onSendKeyComboDelayed(Protocol.MOD_CTRL, Protocol.KEY_M, 50L)
        invalidate()
    }

    fun updateBridgeState(newState: BridgeState) {
        bridgeState = newState
        if (!dialEngaged) {
            dialPreviewSlot = newState.activeSlot.coerceIn(0, (newState.slotCount - 1).coerceAtLeast(0))
        }
        if (recState == RecState.IDLE && prevPcDraft && !newState.hasDraftText) {
            localHasDraft = false
        }
        prevPcDraft = newState.hasDraftText
        invalidate()
    }

    // Visual-only no-op kept for MainActivity compatibility (zero text UI)
    fun showToast(@Suppress("UNUSED_PARAMETER") msg: String, @Suppress("UNUSED_PARAMETER") color: Int, @Suppress("UNUSED_PARAMETER") durationMs: Long = 1600L) {
        invalidate()
    }

    private fun openVolumeOverlay() {
        overlay = OverlayMode.VOLUME
        resetVolAutoHide(3500L)
        invalidate()
    }

    private fun resetVolAutoHide(ms: Long) {
        handler.removeCallbacks(volAutoHideRunnable)
        handler.postDelayed(volAutoHideRunnable, ms)
    }

    private fun openTrackpad() {
        overlay = OverlayMode.TRACKPAD
        tpPrevCount = 0
        tpDragging = false
        airClutchActive = false
        airDragging = false
        airReticleX = 0f
        airReticleY = 0f
        tpPoints.clear()
        if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE && callbacks?.onAirMouseSupported() != true) {
            tpSubmode = 0
        }
        if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            callbacks?.onAirMouseStart()
        } else {
            callbacks?.onAirMouseStop()
        }
        callbacks?.onTpMode(true, tpSubmode)
        hapticTick()
        invalidate()
    }

    private fun closeTrackpad() {
        handler.removeCallbacks(tpDragRunnable)
        handler.removeCallbacks(airPresetLongRunnable)
        if (tpDragging || airDragging) {
            callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_END)
            tpDragging = false
            airDragging = false
        }
        if (airClutchActive) {
            callbacks?.onAirMouseSetClutch(false)
            airClutchActive = false
        }
        callbacks?.onAirMouseSetDragging(false)
        callbacks?.onAirMouseStop()
        callbacks?.onTpGesture(Protocol.TP_GESTURE_RELEASE_ALL)
        callbacks?.onTpMode(false, tpSubmode)
        overlay = OverlayMode.NONE
        tpPoints.clear()
        hapticTick()
        invalidate()
    }

    private fun setTrackpadSubmode(target: Int) {
        val airSupported = callbacks?.onAirMouseSupported() == true
        val next = if (target == WatchAirMouse.SUBMODE_AIR_MOUSE && !airSupported) 0 else target.coerceIn(0, 2)
        val prev = tpSubmode
        if (prev == next) return

        if (prev == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            if (airDragging) {
                callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_END)
                airDragging = false
            }
            callbacks?.onAirMouseSetClutch(false)
            callbacks?.onAirMouseSetDragging(false)
            callbacks?.onAirMouseStop()
            airClutchActive = false
        }
        tpSubmode = next
        if (next == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            val ok = callbacks?.onAirMouseStart() == true
            if (!ok) {
                tpSubmode = 0
            }
        }
        callbacks?.onTpMode(true, tpSubmode)
        hapticTick()
        invalidate()
    }

    private fun shouldShowSend(): Boolean {
        val pcDraft = SystemClock.elapsedRealtime() >= sendHideGraceUntilMs && bridgeState.hasDraftText
        return recState != RecState.IDLE || localHasDraft || pcDraft
    }

    private fun resetBezelAutoRevert() {
        handler.removeCallbacks(bezelAutoRevertRunnable)
        if (bezelMode == BezelMode.CHATS && !bezelBtnHeld) {
            handler.postDelayed(bezelAutoRevertRunnable, 6000L)
        }
    }

    // =========================================================================
    // Physical Rotating Bezel / Crown (default SCROLL; CHATS when toggled/held)
    // =========================================================================
    override fun onGenericMotionEvent(event: MotionEvent): Boolean {
        if (event.action == MotionEvent.ACTION_SCROLL &&
            event.isFromSource(InputDevice.SOURCE_ROTARY_ENCODER)
        ) {
            val delta = -event.getAxisValue(MotionEvent.AXIS_SCROLL)
            if (delta != 0f) {
                bezelAccum += delta
                val threshold = 0.55f
                while (abs(bezelAccum) >= threshold) {
                    val step = if (bezelAccum > 0f) 1 else -1
                    bezelAccum -= step * threshold
                    onBezelStep(step)
                }
                return true
            }
        }
        return super.onGenericMotionEvent(event)
    }

    private fun onBezelStep(dir: Int) {
        when (overlay) {
            OverlayMode.VOLUME -> {
                val cur = callbacks?.onVolumeGet() ?: 90
                val next = (cur + dir * 5).coerceIn(0, 100)
                if (next > 0) volPrevNonZero = next
                callbacks?.onVolumeSet(next, true)
                hapticTick()
                resetVolAutoHide(3500L)
                invalidate()
            }
            OverlayMode.TRACKPAD -> {
                val sy = (-dir * 14).coerceIn(-127, 127)
                callbacks?.onTpFrame(
                    flags = Protocol.TP_FLAG_TOUCH_ACTIVE or Protocol.TP_FLAG_TWO_FINGER,
                    nFingers = 2,
                    dx = 0, dy = 0, sx = 0, sy = sy, pinch = 0,
                    x0 = 240, y0 = 240, speedU8 = 20, angleQ8 = 0
                )
                hapticTick()
            }
            OverlayMode.NONE -> {
                val effectiveMode = if (bezelBtnHeld) BezelMode.CHATS else bezelMode
                if (effectiveMode == BezelMode.SCROLL) {
                    val key = if (dir > 0) Protocol.KEY_PAGE_DOWN else Protocol.KEY_PAGE_UP
                    callbacks?.onSendKeyCombo(Protocol.MOD_NONE, key)
                    bezelScrollFlashDir = dir
                    bezelScrollFlashUntilMs = SystemClock.elapsedRealtime() + 320L
                    hapticTick()
                    invalidate()
                } else {
                    if (bezelBtnHeld) {
                        bezelRotatedWhileHeld = true
                    } else {
                        resetBezelAutoRevert()
                    }
                    val count = bridgeState.slotCount.coerceIn(1, Protocol.MAX_SLOTS)
                    if (count <= 1) return
                    val base = if (dialEngaged) dialPreviewSlot else bridgeState.activeSlot.coerceIn(0, count - 1)
                    val next = (base + dir + count) % count
                    dialEngaged = true
                    dialPreviewSlot = next
                    dialDragDeg = next * (360f / count)
                    hapticTick()
                    handler.removeCallbacks(bezelCommitRunnable)
                    if (!bezelBtnHeld) {
                        handler.postDelayed(bezelCommitRunnable, 340L)
                    }
                    invalidate()
                }
            }
        }
    }

    // =========================================================================
    // Touch Handling
    // =========================================================================
    private fun toVx(sx: Float): Float = (sx - offsetX) / viewScale
    private fun toVy(sy: Float): Float = (sy - offsetY) / viewScale

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (overlay == OverlayMode.TRACKPAD) {
            return handleTrackpadTouch(event)
        }
        val vx = toVx(event.x)
        val vy = toVy(event.y)

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                requestFocus()
                longPressFired = false
                touchDownX = vx
                touchDownY = vy
                activeZone = hitTest(vx, vy)
                pressedZone = activeZone
                when (activeZone) {
                    HitZone.BTN_REC -> if (recState == RecState.PAUSED) {
                        handler.postDelayed(longPressRunnable, 520L)
                    }
                    HitZone.BTN_STOP -> handler.postDelayed(longPressRunnable, 550L)
                    HitZone.BTN_TTS -> handler.postDelayed(longPressRunnable, 420L)
                    HitZone.BTN_TRACKPAD -> handler.postDelayed(longPressRunnable, 800L)
                    HitZone.BTN_BEZEL_MODE -> {
                        bezelBtnHeld = true
                        bezelRotatedWhileHeld = false
                        handler.removeCallbacks(bezelAutoRevertRunnable)
                    }
                    HitZone.DIAL_RIM -> {
                        dialLastDeg = pointToClockDeg(vx - cx, vy - cy)
                        dialMovedDeg = 0f
                        val count = bridgeState.slotCount.coerceIn(1, Protocol.MAX_SLOTS)
                        dialPreviewSlot = bridgeState.activeSlot.coerceIn(0, count - 1)
                        dialDragDeg = dialPreviewSlot * (360f / count)
                    }
                    HitZone.VOL_ARC -> {
                        applyVolumeFromPoint(vx, vy, persist = false)
                        resetVolAutoHide(3500L)
                    }
                    else -> Unit
                }
                invalidate()
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                val dist = hypot(vx - touchDownX, vy - touchDownY)
                if (dist > 14f && (activeZone == HitZone.BTN_REC || activeZone == HitZone.BTN_STOP ||
                        activeZone == HitZone.BTN_TTS || activeZone == HitZone.BTN_TRACKPAD)
                ) {
                    handler.removeCallbacks(longPressRunnable)
                }
                when (activeZone) {
                    HitZone.DIAL_RIM -> {
                        val curDeg = pointToClockDeg(vx - cx, vy - cy)
                        var delta = curDeg - dialLastDeg
                        while (delta > 180f) delta -= 360f
                        while (delta <= -180f) delta += 360f
                        dialLastDeg = curDeg
                        dialMovedDeg += abs(delta)
                        if (!dialEngaged && dialMovedDeg >= 12f) {
                            dialEngaged = true
                            handler.removeCallbacks(bezelCommitRunnable)
                        }
                        if (dialEngaged) {
                            dialDragDeg = wrap360(dialDragDeg + delta)
                            val count = bridgeState.slotCount.coerceIn(1, Protocol.MAX_SLOTS)
                            val hovered = degToSlot(dialDragDeg, count)
                            if (hovered != dialPreviewSlot) {
                                dialPreviewSlot = hovered
                                hapticTick()
                            }
                            invalidate()
                        }
                    }
                    HitZone.VOL_ARC -> {
                        applyVolumeFromPoint(vx, vy, persist = false)
                        resetVolAutoHide(3500L)
                        invalidate()
                    }
                    else -> Unit
                }
                return true
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                handler.removeCallbacks(longPressRunnable)
                val cancelled = event.actionMasked == MotionEvent.ACTION_CANCEL
                val zone = activeZone
                activeZone = HitZone.NONE
                pressedZone = HitZone.NONE

                if (!cancelled) {
                    if (zone == HitZone.BTN_BEZEL_MODE) {
                        val rotated = bezelRotatedWhileHeld
                        bezelBtnHeld = false
                        bezelRotatedWhileHeld = false
                        if (rotated) {
                            handler.removeCallbacks(bezelCommitRunnable)
                            handler.removeCallbacks(bezelAutoRevertRunnable)
                            bezelMode = BezelMode.SCROLL
                            if (dialEngaged) {
                                dialEngaged = false
                                localHasDraft = false
                                hapticStrong()
                                callbacks?.onSelectSlot(dialPreviewSlot)
                            }
                        } else {
                            handleTap(zone)
                        }
                    } else if (zone == HitZone.DIAL_RIM && dialEngaged) {
                        dialEngaged = false
                        if (dialPreviewSlot != bridgeState.activeSlot) {
                            localHasDraft = false
                            hapticStrong()
                            callbacks?.onSelectSlot(dialPreviewSlot)
                        }
                    } else if (zone == HitZone.VOL_ARC) {
                        applyVolumeFromPoint(vx, vy, persist = true)
                        resetVolAutoHide(3000L)
                    } else if (!longPressFired) {
                        handleTap(zone)
                    }
                } else {
                    bezelBtnHeld = false
                    bezelRotatedWhileHeld = false
                    dialEngaged = false
                }
                invalidate()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    private fun handleTap(zone: HitZone) {
        when (zone) {
            HitZone.BTN_BEZEL_MODE -> {
                bezelMode = if (bezelMode == BezelMode.SCROLL) BezelMode.CHATS else BezelMode.SCROLL
                hapticTick()
                if (bezelMode == BezelMode.CHATS) {
                    resetBezelAutoRevert()
                } else {
                    handler.removeCallbacks(bezelAutoRevertRunnable)
                }
            }
            HitZone.BTN_REC -> {
                hapticStrong()
                if (recState == RecState.IDLE) {
                    // MUST start mic + send HELLO(audioStreaming=true) BEFORE Ctrl+M
                    val started = callbacks?.onEnsureMicPermissionAndStart() ?: false
                    if (started) {
                        recState = RecState.ACTIVE
                        localHasDraft = true
                        sendHideGraceUntilMs = 0L
                        callbacks?.onSendKeyComboDelayed(Protocol.MOD_CTRL, Protocol.KEY_M, 50L)
                    }
                } else if (recState == RecState.PAUSED) {
                    // Unmute + send HELLO(audioStreaming=true) BEFORE Ctrl+M
                    callbacks?.onSetMicMuted(false)
                    recState = RecState.ACTIVE
                    localHasDraft = true
                    sendHideGraceUntilMs = 0L
                    callbacks?.onSendKeyComboDelayed(Protocol.MOD_CTRL, Protocol.KEY_M, 50L)
                } else {
                    recState = RecState.PAUSED
                    callbacks?.onSetMicMuted(true)
                    callbacks?.onSendKeyCombo(Protocol.MOD_CTRL, Protocol.KEY_M)
                }
            }
            HitZone.BTN_SEND -> {
                hapticStrong()
                if (recState == RecState.ACTIVE) {
                    callbacks?.onSendKeyCombo(Protocol.MOD_CTRL, Protocol.KEY_M)
                    callbacks?.onSendKeyComboDelayed(Protocol.MOD_NONE, Protocol.KEY_ENTER, 450L)
                } else {
                    callbacks?.onSendKeyCombo(Protocol.MOD_NONE, Protocol.KEY_ENTER)
                }
                recState = RecState.IDLE
                localHasDraft = false
                sendHideGraceUntilMs = SystemClock.elapsedRealtime() + 1500L
                sendFlashUntilMs = SystemClock.elapsedRealtime() + 260L
                callbacks?.onStopMic()
            }
            HitZone.BTN_STOP -> {
                hapticStrong()
                if (recState != RecState.IDLE) {
                    recState = RecState.IDLE
                    callbacks?.onStopMic()
                }
                if (bridgeState.online) {
                    callbacks?.onStopAgent()
                } else {
                    callbacks?.onSendKeyCombo(Protocol.MOD_CTRL, Protocol.KEY_D)
                }
            }
            HitZone.BTN_TTS -> {
                hapticTick()
                if (bridgeState.online) {
                    callbacks?.onTtsToggle()
                }
            }
            HitZone.BTN_TRACKPAD -> openTrackpad()
            HitZone.VOL_CENTER -> {
                val cur = callbacks?.onVolumeGet() ?: 90
                if (cur > 0) {
                    volPrevNonZero = cur
                    callbacks?.onVolumeSet(0, true)
                } else {
                    callbacks?.onVolumeSet(if (volPrevNonZero > 0) volPrevNonZero else 90, true)
                }
                hapticTick()
                resetVolAutoHide(3500L)
            }
            HitZone.VOL_VOICE -> {
                callbacks?.onTtsCycleVoice()
                hapticTick()
                resetVolAutoHide(3500L)
            }
            HitZone.VOL_TONE -> {
                callbacks?.onToneCycle()
                hapticTick()
                resetVolAutoHide(3500L)
            }
            HitZone.VOL_OUTPUT -> {
                callbacks?.onTtsCycleOutput()
                hapticTick()
                resetVolAutoHide(3500L)
            }
            HitZone.VOL_SCRIM -> {
                handler.removeCallbacks(volAutoHideRunnable)
                overlay = OverlayMode.NONE
            }
            else -> Unit
        }
    }

    private fun hitTest(x: Float, y: Float): HitZone {
        return when (overlay) {
            OverlayMode.VOLUME -> {
                if (dist(x, y, cx, cy) <= volCenterR + 10f) HitZone.VOL_CENTER
                else if (dist(x, y, volVoiceCx, volVoiceCy) <= volBtnR + 8f) HitZone.VOL_VOICE
                else if (dist(x, y, volToneCx, volToneCy) <= volBtnR + 8f) HitZone.VOL_TONE
                else if (dist(x, y, volOutputCx, volOutputCy) <= volBtnR + 8f) HitZone.VOL_OUTPUT
                else if (dist(x, y, cx, cy) in (volArcRadius - 34f)..(volArcRadius + 34f)) HitZone.VOL_ARC
                else HitZone.VOL_SCRIM
            }
            OverlayMode.NONE -> {
                when {
                    dist(x, y, recCx, recCy) <= recR + 6f -> HitZone.BTN_REC
                    shouldShowSend() && dist(x, y, sendCx, sendCy) <= sendR + 10f -> HitZone.BTN_SEND
                    bridgeState.agentWorking && dist(x, y, stopCx, stopCy) <= stopR + 10f -> HitZone.BTN_STOP
                    dist(x, y, tpBtnCx, tpBtnCy) <= tpBtnR + 10f -> HitZone.BTN_TRACKPAD
                    dist(x, y, bezelBtnCx, bezelBtnCy) <= bezelBtnR + 10f -> HitZone.BTN_BEZEL_MODE
                    dist(x, y, ttsCx, ttsCy) <= ttsR + 10f -> HitZone.BTN_TTS
                    dist(x, y, cx, cy) >= 175f -> HitZone.DIAL_RIM
                    else -> HitZone.NONE
                }
            }
            OverlayMode.TRACKPAD -> HitZone.TP_PAD
        }
    }

    // =========================================================================
    // Trackpad + Air Mouse Multi-Touch Handling (100% Symbolic)
    // =========================================================================
    private fun handleTrackpadTouch(event: MotionEvent): Boolean {
        val now = SystemClock.elapsedRealtime()
        val action = event.actionMasked
        val count = event.pointerCount

        if (action == MotionEvent.ACTION_DOWN) {
            val vx = toVx(event.x)
            val vy = toVy(event.y)
            tpPoints.clear()

            if (dist(vx, vy, tpCloseCx, tpCloseCy) <= tpCloseR + 10f) {
                activeZone = HitZone.TP_CLOSE; invalidate(); return true
            }
            if (dist(vx, vy, tpModeMagCx, tpModeMagCy) <= tpModeBtnR + 8f) {
                activeZone = HitZone.TP_MODE_MAG; invalidate(); return true
            }
            if (dist(vx, vy, tpModeManCx, tpModeManCy) <= tpModeBtnR + 8f) {
                activeZone = HitZone.TP_MODE_MAN; invalidate(); return true
            }
            if (dist(vx, vy, tpModeAirCx, tpModeAirCy) <= tpModeBtnR + 8f) {
                activeZone = HitZone.TP_MODE_AIR; invalidate(); return true
            }
            if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
                if (dist(vx, vy, tpAirSensCx, tpAirSensCy) <= tpAirSideR + 10f) {
                    activeZone = HitZone.TP_AIR_SENS; invalidate(); return true
                }
                if (dist(vx, vy, tpAirPresetCx, tpAirPresetCy) <= tpAirSideR + 10f) {
                    activeZone = HitZone.TP_AIR_PRESET
                    airPresetLongFired = false
                    handler.postDelayed(airPresetLongRunnable, 500L)
                    invalidate()
                    return true
                }
            }

            for (i in 0 until min(count, 2)) {
                tpPoints.add(toVx(event.getX(i)) to toVy(event.getY(i)))
            }
            activeZone = HitZone.TP_PAD
            tpId0 = event.getPointerId(0)
            tpPrevX0 = vx
            tpPrevY0 = vy
            tpDownX0 = vx
            tpDownY0 = vy
            tpDownMs = now
            tpLastMoveMs = now
            tpTravel1F = 0f
            tpHad2F = false
            tpPrevCount = 1
            handler.removeCallbacks(tpDragRunnable)
            handler.postDelayed(tpDragRunnable, 220L)

            if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
                callbacks?.onAirMouseTapFreeze(WatchAirMouse.DEFAULT_TAP_FREEZE_MS)
            } else {
                val flags = Protocol.TP_FLAG_TOUCH_ACTIVE or Protocol.TP_FLAG_FIRST_FRAME or
                    (if (tpSubmode == 1) Protocol.TP_FLAG_MANUAL_REQ else 0)
                callbacks?.onTpFrame(flags, 1, 0, 0, 0, 0, 0, vx.toInt(), vy.toInt(), 0, 0)
            }
            invalidate()
            return true
        }

        when (activeZone) {
            HitZone.TP_CLOSE -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP) closeTrackpad() else invalidate()
                }
                return true
            }
            HitZone.TP_MODE_MAG -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP) setTrackpadSubmode(0) else invalidate()
                }
                return true
            }
            HitZone.TP_MODE_MAN -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP) setTrackpadSubmode(1) else invalidate()
                }
                return true
            }
            HitZone.TP_MODE_AIR -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP) setTrackpadSubmode(WatchAirMouse.SUBMODE_AIR_MOUSE) else invalidate()
                }
                return true
            }
            HitZone.TP_AIR_SENS -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP) {
                        callbacks?.onAirMouseCycleSens()
                        hapticTick()
                    }
                    invalidate()
                }
                return true
            }
            HitZone.TP_AIR_PRESET -> {
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    handler.removeCallbacks(airPresetLongRunnable)
                    activeZone = HitZone.NONE
                    if (action == MotionEvent.ACTION_UP && !airPresetLongFired) {
                        callbacks?.onAirMouseCyclePreset()
                        hapticTick()
                    }
                    invalidate()
                }
                return true
            }
            else -> Unit
        }

        if (tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE) {
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                tpPoints.clear()
            } else if (activeZone == HitZone.TP_PAD) {
                tpPoints.clear()
                for (i in 0 until min(count, 2)) {
                    tpPoints.add(toVx(event.getX(i)) to toVy(event.getY(i)))
                }
            }
            return handleAirMousePadTouch(action, count, now)
        }

        if (activeZone == HitZone.TP_PAD && action != MotionEvent.ACTION_UP && action != MotionEvent.ACTION_CANCEL) {
            tpPoints.clear()
            for (i in 0 until min(count, 2)) {
                tpPoints.add(toVx(event.getX(i)) to toVy(event.getY(i)))
            }
        }

        when (action) {
            MotionEvent.ACTION_POINTER_DOWN -> {
                handler.removeCallbacks(tpDragRunnable)
                if (count >= 2 && tpPoints.size >= 2) {
                    tpHad2F = true
                    val p0 = tpPoints[0]
                    val p1 = tpPoints[1]
                    tp2fPrevCx = (p0.first + p1.first) * 0.5f
                    tp2fPrevCy = (p0.second + p1.second) * 0.5f
                    tp2fPrevDist = hypot(p1.first - p0.first, p1.second - p0.second)
                    tp2fTravelC = 0f
                    tp2fTravelP = 0f
                    tpPrevCount = 2
                }
            }

            MotionEvent.ACTION_MOVE -> {
                if (count >= 2 && tpPoints.size >= 2) {
                    tpHad2F = true
                    val p0 = tpPoints[0]
                    val p1 = tpPoints[1]
                    val cpx = (p0.first + p1.first) * 0.5f
                    val cpy = (p0.second + p1.second) * 0.5f
                    val d = hypot(p1.first - p0.first, p1.second - p0.second)
                    if (tpPrevCount < 2) {
                        tp2fPrevCx = cpx
                        tp2fPrevCy = cpy
                        tp2fPrevDist = d
                        tpPrevCount = 2
                    } else {
                        val sx = ((cpx - tp2fPrevCx) * 1.15f).roundToInt()
                        val sy = ((cpy - tp2fPrevCy) * 1.15f).roundToInt()
                        val pinch = ((d - tp2fPrevDist) * 1.2f).roundToInt()
                        tp2fTravelC += hypot(cpx - tp2fPrevCx, cpy - tp2fPrevCy)
                        tp2fTravelP += abs(d - tp2fPrevDist)
                        tp2fPrevCx = cpx
                        tp2fPrevCy = cpy
                        tp2fPrevDist = d
                        if (sx != 0 || sy != 0 || pinch != 0) {
                            callbacks?.onTpFrame(
                                Protocol.TP_FLAG_TOUCH_ACTIVE or Protocol.TP_FLAG_TWO_FINGER,
                                2, 0, 0, sx, sy, pinch, cpx.toInt(), cpy.toInt(), 30, 0
                            )
                        }
                    }
                } else if (count == 1) {
                    val idx = event.findPointerIndex(tpId0).takeIf { it >= 0 } ?: 0
                    val x = toVx(event.getX(idx))
                    val y = toVy(event.getY(idx))
                    val dxF = x - tpPrevX0
                    val dyF = y - tpPrevY0
                    val dtMs = (now - tpLastMoveMs).coerceAtLeast(1L).toFloat()
                    tpPrevX0 = x
                    tpPrevY0 = y
                    tpLastMoveMs = now
                    val step = hypot(dxF, dyF)
                    tpTravel1F += step
                    if (tpTravel1F > 12f) handler.removeCallbacks(tpDragRunnable)
                    val dx = dxF.roundToInt()
                    val dy = dyF.roundToInt()
                    if (dx != 0 || dy != 0) {
                        val speedU8 = ((step / dtMs) * 100f).roundToInt().coerceIn(0, 255)
                        val ang = atan2(dyF, dxF).let { if (it < 0) it + 2f * PI.toFloat() else it }
                        val angQ8 = ((ang / (2f * PI.toFloat())) * 255f).roundToInt().coerceIn(0, 255)
                        val flags = Protocol.TP_FLAG_TOUCH_ACTIVE or
                            (if (tpDragging) Protocol.TP_FLAG_DRAGGING else 0) or
                            (if (tpSubmode == 1) Protocol.TP_FLAG_MANUAL_REQ else 0)
                        callbacks?.onTpFrame(flags, 1, dx, dy, 0, 0, 0, x.toInt(), y.toInt(), speedU8, angQ8)
                    }
                    tpPrevCount = 1
                }
                invalidate()
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                handler.removeCallbacks(tpDragRunnable)
                val dur = now - tpDownMs
                if (action == MotionEvent.ACTION_UP) {
                    if (tpDragging) {
                        callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_END)
                        tpDragging = false
                    } else if (tpHad2F) {
                        if (dur <= 280L && tp2fTravelC < 18f && tp2fTravelP < 20f) {
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_TAP_RIGHT)
                        }
                    } else if (dur <= 220L && tpTravel1F < 14f) {
                        if (now - tpLastTapUpMs <= 280L) {
                            tpLastTapUpMs = 0L
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_DOUBLE_TAP)
                        } else {
                            tpLastTapUpMs = now
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_TAP_LEFT)
                        }
                    }
                } else {
                    callbacks?.onTpGesture(Protocol.TP_GESTURE_RELEASE_ALL)
                    tpDragging = false
                }
                callbacks?.onTpFrame(Protocol.TP_FLAG_LAST_FRAME, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
                tpPrevCount = 0
                activeZone = HitZone.NONE
                tpPoints.clear()
                invalidate()
            }
        }
        return true
    }

    private fun handleAirMousePadTouch(action: Int, count: Int, now: Long): Boolean {
        when (action) {
            MotionEvent.ACTION_POINTER_DOWN -> {
                if (count >= 2) {
                    tpHad2F = true
                    tpPrevCount = 2
                    if (airClutchActive) {
                        airClutchActive = false
                        callbacks?.onAirMouseSetClutch(false)
                    }
                    handler.removeCallbacks(tpDragRunnable)
                    handler.postDelayed(tpDragRunnable, 220L)
                }
                invalidate()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                handler.removeCallbacks(tpDragRunnable)
                val dur = now - tpDownMs
                if (action == MotionEvent.ACTION_UP) {
                    if (airDragging) {
                        callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_END)
                        callbacks?.onAirMouseSetDragging(false)
                        airDragging = false
                    } else if (airClutchActive) {
                        callbacks?.onAirMouseSetClutch(false)
                        airClutchActive = false
                    } else if (tpHad2F) {
                        if (dur <= 280L) {
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_TAP_RIGHT)
                        }
                    } else if (dur <= 240L) {
                        if (now - tpLastTapUpMs <= 280L) {
                            tpLastTapUpMs = 0L
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_DOUBLE_TAP)
                        } else {
                            tpLastTapUpMs = now
                            hapticTick()
                            callbacks?.onTpGesture(Protocol.TP_GESTURE_TAP_LEFT)
                        }
                    }
                } else {
                    if (airDragging) {
                        callbacks?.onTpGesture(Protocol.TP_GESTURE_DRAG_END)
                        callbacks?.onAirMouseSetDragging(false)
                        airDragging = false
                    }
                    if (airClutchActive) {
                        callbacks?.onAirMouseSetClutch(false)
                        airClutchActive = false
                    }
                }
                tpPrevCount = 0
                activeZone = HitZone.NONE
                tpPoints.clear()
                invalidate()
            }
        }
        return true
    }

    // =========================================================================
    // Rendering (480x480 Circular AMOLED — 100% Symbolic, Zero Text)
    // =========================================================================
    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(Color.BLACK)
        canvas.save()
        canvas.translate(offsetX, offsetY)
        canvas.scale(viewScale, viewScale)

        fillPaint.color = colBase
        canvas.drawCircle(cx, cy, 240f, fillPaint)

        when (overlay) {
            OverlayMode.TRACKPAD -> drawTrackpadOverlay(canvas)
            OverlayMode.VOLUME -> {
                drawConsole(canvas)
                drawVolumeOverlay(canvas)
            }
            OverlayMode.NONE -> drawConsole(canvas)
        }
        canvas.restore()
    }

    private fun drawConsole(canvas: Canvas) {
        drawDialRing(canvas)
        drawAuroraAndRecordOrb(canvas)
        if (bridgeState.agentWorking) drawStopButton(canvas)
        if (shouldShowSend()) drawSendButton(canvas)
        drawTrackpadButton(canvas)
        drawBezelModeButton(canvas)
        drawTtsButton(canvas)
    }

    private fun drawDialRing(canvas: Canvas) {
        val count = bridgeState.slotCount.coerceIn(1, Protocol.MAX_SLOTS)
        val shown = if (dialEngaged) dialPreviewSlot else bridgeState.activeSlot.coerceIn(0, count - 1)
        val sectorDeg = 360f / count
        val arcSpan = (sectorDeg * 0.72f).coerceIn(24f, 54f)
        val chatsActive = bezelBtnHeld || bezelMode == BezelMode.CHATS || dialEngaged
        val online = bridgeState.online

        tmpRect.set(cx - dialRadius, cy - dialRadius, cx + dialRadius, cy + dialRadius)
        strokePaint.strokeWidth = if (chatsActive) 8f else 6f
        strokePaint.color = if (online) colRingTrack else colOfflineRing
        canvas.drawArc(tmpRect, 0f, 360f, false, strokePaint)

        val now = SystemClock.elapsedRealtime()
        if (!chatsActive && now < bezelScrollFlashUntilMs && bezelScrollFlashDir != 0) {
            strokePaint.color = colCyan
            strokePaint.strokeWidth = 7f
            if (bezelScrollFlashDir > 0) {
                canvas.drawArc(tmpRect, -20f, 120f, false, strokePaint)
            } else {
                canvas.drawArc(tmpRect, 140f, 120f, false, strokePaint)
            }
        }

        if (chatsActive) {
            val centerDeg = if (dialEngaged) (270f + dialDragDeg) else (270f + shown * sectorDeg)
            strokePaint.strokeWidth = 8f
            strokePaint.color = colPurple
            canvas.drawArc(tmpRect, centerDeg - arcSpan * 0.5f, arcSpan, false, strokePaint)

            for (i in 0 until count) {
                val rad = ((i * sectorDeg) - 90f) * (PI / 180.0)
                val dx = (cx + dialRadius * cos(rad)).toFloat()
                val dy = (cy + dialRadius * sin(rad)).toFloat()
                val isShown = i == shown
                fillPaint.color = if (isShown) colCyan else colDotDim
                canvas.drawCircle(dx, dy, if (isShown) 7.5f else 3.5f, fillPaint)
            }
        }
    }

    private fun buildAuroraPath(rBase: Float, f1: Int, f2: Int, w1: Float, w2: Float, phase: Float, a1: Float, a2: Float) {
        auroraPath.reset()
        val minR = recR + 6f
        val maxR = 104f
        for (i in 0 until waveSamples) {
            val c = cosTable[i]
            val s = sinTable[i]
            val idx1 = (i * f1) % waveSamples
            val idx2 = (i * f2) % waveSamples
            val s1 = sin(waveTime * w1 + phase) * cosTable[idx1] + cos(waveTime * w1 + phase) * sinTable[idx1]
            val s2 = sin(waveTime * w2 + phase) * cosTable[idx2] + cos(waveTime * w2 + phase) * sinTable[idx2]
            val r = (rBase + a1 * s1 + a2 * s2).coerceIn(minR, maxR)
            val px = recCx + r * c
            val py = recCy + r * s
            if (i == 0) auroraPath.moveTo(px, py) else auroraPath.lineTo(px, py)
        }
        auroraPath.close()
    }

    private fun drawAuroraAndRecordOrb(canvas: Canvas) {
        when (recState) {
            RecState.PAUSED -> {
                tmpRect.set(recCx - 92f, recCy - 92f, recCx + 92f, recCy + 92f)
                strokePaint.strokeWidth = 3.6f
                strokePaint.color = Color.argb(95, 217, 119, 6)
                canvas.drawArc(tmpRect, 0f, 360f, false, strokePaint)
                strokePaint.strokeWidth = 6f
                strokePaint.color = Color.argb(225, 252, 211, 77)
                canvas.drawArc(tmpRect, -90f, 100f, false, strokePaint)
            }
            RecState.IDLE, RecState.ACTIVE -> {
                val active = recState == RecState.ACTIVE
                val lvl = smoothedMicLvl.coerceIn(0f, 1f)
                val rotDeg = if (active) (waveTime * 46f) else (waveTime * 14f)
                auroraMatrix.setRotate(rotDeg, recCx, recCy)
                auroraShader.setLocalMatrix(auroraMatrix)

                if (active) {
                    fillPaint.color = Color.argb(58, 220, 38, 38)
                    canvas.drawCircle(recCx, recCy, 98f, fillPaint)
                }

                val a01 = if (active) (4.2f + 7.2f * lvl) else 2.2f
                val a02 = if (active) (2.2f + 3.4f * lvl) else 1.2f
                buildAuroraPath(93f, 3, 5, 0.60f, -0.45f, 0.00f, a01, a02)
                auroraGlowPaint.alpha = if (active) 95 else 52
                canvas.drawPath(auroraPath, auroraGlowPaint)
                canvas.drawPath(auroraPath, auroraWavePaints[0])

                val a11 = if (active) (3.4f + 5.8f * lvl) else 1.7f
                val a12 = if (active) (1.8f + 2.8f * lvl) else 1.0f
                buildAuroraPath(91.5f, 4, 2, -0.75f, 0.50f, 1.15f, a11, a12)
                canvas.drawPath(auroraPath, auroraWavePaints[1])

                val a21 = if (active) (2.8f + 4.4f * lvl) else 1.3f
                val a22 = if (active) (1.6f + 2.4f * lvl) else 0.8f
                buildAuroraPath(90f, 5, 3, 0.95f, 0.65f, 2.35f, a21, a22)
                canvas.drawPath(auroraPath, auroraWavePaints[2])
            }
        }

        val now = SystemClock.elapsedRealtime()
        val delFlash = now < deleteFlashUntilMs

        val orbShader: Shader
        val rimCol: Int
        val rimW: Float
        when {
            delFlash -> { orbShader = recFillPaused; rimCol = colText; rimW = 4f }
            recState == RecState.ACTIVE -> { orbShader = recFillActive; rimCol = colRedLight; rimW = 4f }
            recState == RecState.PAUSED -> { orbShader = recFillPaused; rimCol = colAmberLight; rimW = 3.8f }
            else -> { orbShader = recFillIdle; rimCol = colCyan; rimW = 3f }
        }
        shaderFillPaint.shader = orbShader
        canvas.drawCircle(recCx, recCy, recR, shaderFillPaint)
        strokePaint.strokeWidth = rimW
        strokePaint.color = if (pressedZone == HitZone.BTN_REC) colText else rimCol
        canvas.drawCircle(recCx, recCy, recR, strokePaint)

        when {
            delFlash -> drawCloseX(canvas, recCx, recCy, 28f, colText, 7.5f)
            recState == RecState.ACTIVE -> {
                // 5 wide animated equalizer bars (12 px wide, up to 84 px tall)
                val norm = smoothedMicLvl.coerceAtLeast(0.22f)
                for (i in 0 until 5) {
                    val osc = 0.70f + 0.30f * sin(waveTime * 1.4f + eqPhases[i])
                    val h = (18f + 66f * norm * eqWeights[i] * osc).coerceIn(18f, 84f)
                    val bx = recCx + (i - 2) * 20f
                    fillPaint.color = if (h > 62f) colEqPeak else colText
                    canvas.drawRoundRect(bx - 6f, recCy - h * 0.5f, bx + 6f, recCy + h * 0.5f, 6f, 6f, fillPaint)
                }
            }
            recState == RecState.PAUSED -> {
                // Huge pause symbol || (two 18x64 rounded bars)
                fillPaint.color = colText
                canvas.drawRoundRect(recCx - 27f, recCy - 32f, recCx - 9f, recCy + 32f, 6f, 6f, fillPaint)
                canvas.drawRoundRect(recCx + 9f, recCy - 32f, recCx + 27f, recCy + 32f, 6f, 6f, fillPaint)
            }
            else -> drawGiantMicIcon(canvas, recCx, recCy, colText)
        }
    }

    private fun drawStopButton(canvas: Canvas) {
        fillPaint.color = colRedDark
        canvas.drawCircle(stopCx, stopCy, stopR, fillPaint)
        strokePaint.strokeWidth = 3f
        strokePaint.color = if (pressedZone == HitZone.BTN_STOP) colText else colRedRim
        canvas.drawCircle(stopCx, stopCy, stopR, strokePaint)

        fillPaint.color = colText
        canvas.drawRoundRect(stopCx - 16f, stopCy - 16f, stopCx + 16f, stopCy + 16f, 5f, 5f, fillPaint)
    }

    private fun drawSendButton(canvas: Canvas) {
        val flash = SystemClock.elapsedRealtime() < sendFlashUntilMs
        fillPaint.color = if (flash) colGreenLight else colGreen
        canvas.drawCircle(sendCx, sendCy, sendR, fillPaint)
        strokePaint.strokeWidth = 3f
        strokePaint.color = if (flash || pressedZone == HitZone.BTN_SEND) colText else colGreenLight
        canvas.drawCircle(sendCx, sendCy, sendR, strokePaint)

        // Giant checkmark
        strokePaint.color = colText
        strokePaint.strokeWidth = 6.5f
        tmpPath.reset()
        tmpPath.moveTo(sendCx - 18f, sendCy + 1f)
        tmpPath.lineTo(sendCx - 5f, sendCy + 14f)
        tmpPath.lineTo(sendCx + 19f, sendCy - 13f)
        canvas.drawPath(tmpPath, strokePaint)
    }

    private fun drawTrackpadButton(canvas: Canvas) {
        fillPaint.color = colSurface
        canvas.drawCircle(tpBtnCx, tpBtnCy, tpBtnR, fillPaint)
        strokePaint.strokeWidth = 2.8f
        strokePaint.color = if (pressedZone == HitZone.BTN_TRACKPAD) colText else colBorder
        canvas.drawCircle(tpBtnCx, tpBtnCy, tpBtnR, strokePaint)

        // Giant trackpad + cursor glyph (~48 px)
        strokePaint.color = colCyan
        strokePaint.strokeWidth = 4.5f
        tmpRect.set(tpBtnCx - 23f, tpBtnCy - 18f, tpBtnCx + 23f, tpBtnCy + 18f)
        canvas.drawRoundRect(tmpRect, 8f, 8f, strokePaint)
        canvas.drawLine(tpBtnCx, tpBtnCy + 6f, tpBtnCx, tpBtnCy + 18f, strokePaint)
        canvas.drawLine(tpBtnCx - 22f, tpBtnCy + 6f, tpBtnCx + 22f, tpBtnCy + 6f, strokePaint)
        // Small cursor arrow inside top area
        fillPaint.color = colCyan
        tmpPath.reset()
        tmpPath.moveTo(tpBtnCx - 6f, tpBtnCy - 12f)
        tmpPath.lineTo(tpBtnCx - 6f, tpBtnCy + 2f)
        tmpPath.lineTo(tpBtnCx - 1f, tpBtnCy - 2f)
        tmpPath.lineTo(tpBtnCx + 5f, tpBtnCy - 1f)
        tmpPath.close()
        canvas.drawPath(tmpPath, fillPaint)
    }

    private fun drawBezelModeButton(canvas: Canvas) {
        val isChats = bezelBtnHeld || bezelMode == BezelMode.CHATS
        val bgCol = if (isChats) colPurpleFill else colSurface
        val bdrCol = when {
            pressedZone == HitZone.BTN_BEZEL_MODE || bezelBtnHeld -> colText
            isChats -> colPurple
            else -> colBorder
        }
        val fgCol = if (isChats) colText else colCyan

        fillPaint.color = bgCol
        canvas.drawCircle(bezelBtnCx, bezelBtnCy, bezelBtnR, fillPaint)
        strokePaint.strokeWidth = if (isChats) 3.4f else 2.8f
        strokePaint.color = bdrCol
        canvas.drawCircle(bezelBtnCx, bezelBtnCy, bezelBtnR, strokePaint)

        // Giant dual chat-bubbles icon (~50 px)
        strokePaint.color = fgCol
        strokePaint.strokeWidth = 4.2f
        // Back bubble (top-right)
        tmpRect.set(bezelBtnCx - 4f, bezelBtnCy - 20f, bezelBtnCx + 24f, bezelBtnCy + 2f)
        canvas.drawRoundRect(tmpRect, 9f, 9f, strokePaint)
        // Front bubble (bottom-left) filled with button bg for clean cut-out
        tmpRect.set(bezelBtnCx - 24f, bezelBtnCy - 10f, bezelBtnCx + 10f, bezelBtnCy + 16f)
        fillPaint.color = bgCol
        canvas.drawRoundRect(tmpRect, 10f, 10f, fillPaint)
        canvas.drawRoundRect(tmpRect, 10f, 10f, strokePaint)
        // Tail tick on front bubble
        tmpPath.reset()
        tmpPath.moveTo(bezelBtnCx - 16f, bezelBtnCy + 15f)
        tmpPath.lineTo(bezelBtnCx - 20f, bezelBtnCy + 23f)
        tmpPath.lineTo(bezelBtnCx - 8f, bezelBtnCy + 15f)
        fillPaint.color = bgCol
        canvas.drawPath(tmpPath, fillPaint)
        canvas.drawPath(tmpPath, strokePaint)
        if (isChats) {
            fillPaint.color = colCyan
            canvas.drawCircle(bezelBtnCx - 12f, bezelBtnCy + 3f, 3f, fillPaint)
            canvas.drawCircle(bezelBtnCx - 2f, bezelBtnCy + 3f, 3f, fillPaint)
        }
    }

    private fun drawTtsButton(canvas: Canvas) {
        val st = bridgeState.ttsState
        val bg: Int
        val bdr: Int
        val icCol: Int
        when (st) {
            Protocol.TTS_STATE_LOADING -> { bg = colSurface; bdr = colAmberLight; icCol = colAmberLight }
            Protocol.TTS_STATE_PLAYING -> { bg = colCyanDark; bdr = colCyan; icCol = colText }
            Protocol.TTS_STATE_PAUSED -> { bg = colAmber; bdr = colAmberLight; icCol = colText }
            Protocol.TTS_STATE_ERROR -> { bg = colSurface; bdr = colRedLight; icCol = colRedLight }
            else -> { bg = colSurface; bdr = colBorder; icCol = colCyan }
        }
        fillPaint.color = bg
        canvas.drawCircle(ttsCx, ttsCy, ttsR, fillPaint)
        strokePaint.strokeWidth = 2.8f
        strokePaint.color = if (pressedZone == HitZone.BTN_TTS) colText else bdr
        canvas.drawCircle(ttsCx, ttsCy, ttsR, strokePaint)

        if (st == Protocol.TTS_STATE_LOADING) {
            tmpRect.set(ttsCx - ttsR - 4f, ttsCy - ttsR - 4f, ttsCx + ttsR + 4f, ttsCy + ttsR + 4f)
            strokePaint.strokeWidth = 4f
            strokePaint.color = colAmberLight
            val startDeg = (waveTime * 110f) % 360f
            canvas.drawArc(tmpRect, startDeg, 100f, false, strokePaint)
        } else if (st == Protocol.TTS_STATE_PLAYING && (callbacks?.onTtsStreaming() == true)) {
            val lvl = callbacks?.onTtsLevelPct() ?: 0
            tmpRect.set(ttsCx - ttsR - 4f, ttsCy - ttsR - 4f, ttsCx + ttsR + 4f, ttsCy + ttsR + 4f)
            strokePaint.strokeWidth = 4f
            strokePaint.color = colCyan
            canvas.drawArc(tmpRect, -90f, lvl.coerceAtLeast(18) * 3.6f, false, strokePaint)
        }

        when (st) {
            Protocol.TTS_STATE_PLAYING -> {
                fillPaint.color = icCol
                canvas.drawRoundRect(ttsCx - 15f, ttsCy - 15f, ttsCx + 15f, ttsCy + 15f, 5f, 5f, fillPaint)
            }
            Protocol.TTS_STATE_PAUSED -> {
                fillPaint.color = icCol
                tmpPath.reset()
                tmpPath.moveTo(ttsCx - 12f, ttsCy - 18f)
                tmpPath.lineTo(ttsCx + 18f, ttsCy)
                tmpPath.lineTo(ttsCx - 12f, ttsCy + 18f)
                tmpPath.close()
                canvas.drawPath(tmpPath, fillPaint)
            }
            else -> drawLargeSpeakerIcon(canvas, ttsCx, ttsCy, 1.05f, icCol, muted = false)
        }
    }

    // =========================================================================
    // Volume Overlay (100% Symbolic, Zero Text)
    // =========================================================================
    private fun drawVolumeOverlay(canvas: Canvas) {
        fillPaint.color = Color.argb(242, 6, 10, 19)
        canvas.drawCircle(cx, cy, 240f, fillPaint)

        val pct = callbacks?.onVolumeGet() ?: 90
        val col = when {
            pct == 0 -> colDim
            pct <= 40 -> colAmberLight
            else -> colCyan
        }

        tmpRect.set(cx - volArcRadius, cy - volArcRadius, cx + volArcRadius, cy + volArcRadius)
        strokePaint.strokeWidth = 28f
        strokePaint.color = colRingTrack
        canvas.drawArc(tmpRect, 150f, 240f, false, strokePaint)

        val sweep = (pct / 100f) * 240f
        if (sweep > 0.5f) {
            strokePaint.color = col
            canvas.drawArc(tmpRect, 150f, sweep, false, strokePaint)
        }

        val knobRad = (150f + sweep) * (PI / 180.0)
        val kx = (cx + volArcRadius * cos(knobRad)).toFloat()
        val ky = (cy + volArcRadius * sin(knobRad)).toFloat()
        fillPaint.color = colText
        canvas.drawCircle(kx, ky, 18f, fillPaint)
        strokePaint.strokeWidth = 3.8f
        strokePaint.color = col
        canvas.drawCircle(kx, ky, 18f, strokePaint)

        // Center mute/unmute speaker circle
        fillPaint.color = colSurface
        canvas.drawCircle(cx, cy, volCenterR, fillPaint)
        strokePaint.strokeWidth = 3.5f
        strokePaint.color = if (pressedZone == HitZone.VOL_CENTER) colText else col
        canvas.drawCircle(cx, cy, volCenterR, strokePaint)
        drawLargeSpeakerIcon(canvas, cx, cy, 1.45f, col, muted = pct == 0)

        // Left: Voice waveform icon button
        fillPaint.color = colSurface
        canvas.drawCircle(volVoiceCx, volVoiceCy, volBtnR, fillPaint)
        strokePaint.strokeWidth = 2.6f
        strokePaint.color = if (pressedZone == HitZone.VOL_VOICE) colText else colCyan
        canvas.drawCircle(volVoiceCx, volVoiceCy, volBtnR, strokePaint)
        strokePaint.color = colCyan
        strokePaint.strokeWidth = 4f
        canvas.drawLine(volVoiceCx - 15f, volVoiceCy - 5f, volVoiceCx - 15f, volVoiceCy + 5f, strokePaint)
        canvas.drawLine(volVoiceCx - 7.5f, volVoiceCy - 13f, volVoiceCx - 7.5f, volVoiceCy + 13f, strokePaint)
        canvas.drawLine(volVoiceCx, volVoiceCy - 17f, volVoiceCx, volVoiceCy + 17f, strokePaint)
        canvas.drawLine(volVoiceCx + 7.5f, volVoiceCy - 11f, volVoiceCx + 7.5f, volVoiceCy + 11f, strokePaint)
        canvas.drawLine(volVoiceCx + 15f, volVoiceCy - 5f, volVoiceCx + 15f, volVoiceCy + 5f, strokePaint)

        // Center: 3-slider Tone EQ icon button (0=Natural cyan, 1=Grave violet, 2=Suave amber, 3=Clara mint)
        val toneIdx = callbacks?.onToneGet() ?: 0
        val toneColor = when (toneIdx) {
            TtsDownlink.TONE_GRAVE -> colPurple
            TtsDownlink.TONE_SUAVE -> colAmberLight
            TtsDownlink.TONE_CLARA -> colGreenLight
            else -> colCyan
        }
        fillPaint.color = colSurface
        canvas.drawCircle(volToneCx, volToneCy, volBtnR, fillPaint)
        strokePaint.strokeWidth = 2.8f
        strokePaint.color = if (pressedZone == HitZone.VOL_TONE) colText else toneColor
        canvas.drawCircle(volToneCx, volToneCy, volBtnR, strokePaint)
        drawToneSlidersIcon(canvas, volToneCx, volToneCy, toneIdx, toneColor)

        // Right: Output icon button (0=PC monitor, 1=watch, 2=both)
        fillPaint.color = colSurface
        canvas.drawCircle(volOutputCx, volOutputCy, volBtnR, fillPaint)
        strokePaint.strokeWidth = 2.6f
        strokePaint.color = if (pressedZone == HitZone.VOL_OUTPUT) colText else colGreenLight
        canvas.drawCircle(volOutputCx, volOutputCy, volBtnR, strokePaint)
        drawOutputModeIcon(canvas, volOutputCx, volOutputCy, bridgeState.ttsOutputMode, colGreenLight)
    }

    // =========================================================================
    // Trackpad & Air Mouse Overlay (100% Symbolic, Zero Text)
    // =========================================================================
    private fun drawTrackpadOverlay(canvas: Canvas) {
        val isAir = tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE
        val cmode = bridgeState.tpCursorMode
        val haloColor = when {
            isAir && airClutchActive -> colAmberLight
            isAir && airDragging -> colGreenLight
            isAir -> colPurple
            cmode == Protocol.TP_CMODE_MAGNETIC -> colCyan
            cmode == Protocol.TP_CMODE_MANUAL -> colAmberLight
            cmode == Protocol.TP_CMODE_DRAG -> colGreenLight
            cmode == Protocol.TP_CMODE_PINCH -> colViolet
            cmode == Protocol.TP_CMODE_SCROLL -> colTeal
            tpSubmode == 1 -> colAmberLight
            else -> colCyan
        }

        // Tactile dot grid
        fillPaint.color = Color.argb(42, 148, 163, 184)
        var gy = 108f
        while (gy <= 368f) {
            var gx = 72f
            while (gx <= 408f) {
                if (dist(gx, gy, cx, cy) <= 198f) {
                    canvas.drawCircle(gx, gy, 1.9f, fillPaint)
                }
                gx += 28f
            }
            gy += 28f
        }

        // Perimeter halo ring
        tmpRect.set(cx - dialRadius, cy - dialRadius, cx + dialRadius, cy + dialRadius)
        strokePaint.strokeWidth = 6f
        strokePaint.color = haloColor
        canvas.drawArc(tmpRect, 0f, 360f, false, strokePaint)

        // Top circular close X button
        fillPaint.color = colSurface
        canvas.drawCircle(tpCloseCx, tpCloseCy, tpCloseR, fillPaint)
        strokePaint.strokeWidth = 2.6f
        strokePaint.color = if (activeZone == HitZone.TP_CLOSE) colText else colBorder
        canvas.drawCircle(tpCloseCx, tpCloseCy, tpCloseR, strokePaint)
        drawCloseX(canvas, tpCloseCx, tpCloseCy, 13f, colText, 5f)
        if (recState == RecState.ACTIVE) {
            fillPaint.color = colRedWave
            canvas.drawCircle(tpCloseCx + tpCloseR + 12f, tpCloseCy, 5.5f, fillPaint)
        }

        // Giant center symbolic indicator
        when (tpSubmode) {
            0 -> drawMagnetIcon(canvas, cx, 212f, 2.0f, haloColor)
            1 -> drawCursorArrowIcon(canvas, cx, 212f, 1.95f, haloColor)
            WatchAirMouse.SUBMODE_AIR_MOUSE -> {
                val baseRx = cx
                val baseRy = 208f
                val rx = baseRx + airReticleX * 52f
                val ry = baseRy + airReticleY * 38f
                strokePaint.strokeWidth = 2.4f
                strokePaint.color = Color.argb(90, 168, 85, 247)
                canvas.drawCircle(baseRx, baseRy, 52f, strokePaint)
                drawCrosshairIcon(canvas, rx, ry, 28f, haloColor, 5f)
                // Subtle center dot
                fillPaint.color = colText
                canvas.drawCircle(rx, ry, 4f, fillPaint)
            }
        }

        // Air Mouse side icon-only controls
        if (isAir) {
            val sens = callbacks?.onAirMouseGetSens() ?: 1.8f
            val sensLevel = when {
                sens < 1.2f -> 1
                sens < 1.6f -> 2
                sens < 2.1f -> 3
                else -> 4
            }
            fillPaint.color = colSurfaceAlt
            canvas.drawCircle(tpAirSensCx, tpAirSensCy, tpAirSideR, fillPaint)
            strokePaint.strokeWidth = 2.6f
            strokePaint.color = if (activeZone == HitZone.TP_AIR_SENS) colText else colPurple
            canvas.drawCircle(tpAirSensCx, tpAirSensCy, tpAirSideR, strokePaint)
            // Ascending step bars
            for (b in 0 until 4) {
                val bh = 10f + b * 6.5f
                val bx = tpAirSensCx - 15f + b * 10f
                fillPaint.color = if (b < sensLevel) colCyan else colDotDim
                canvas.drawRoundRect(bx - 3f, tpAirSensCy + 14f - bh, bx + 3f, tpAirSensCy + 14f, 2f, 2f, fillPaint)
            }

            val preset = callbacks?.onAirMouseGetPreset() ?: WatchAirMouse.OrientationPreset.FACE_TO_USER
            val calibFlash = SystemClock.elapsedRealtime() < airCalibFlashUntilMs
            fillPaint.color = if (calibFlash) colCyanDark else colSurfaceAlt
            canvas.drawCircle(tpAirPresetCx, tpAirPresetCy, tpAirSideR, fillPaint)
            strokePaint.strokeWidth = 2.6f
            strokePaint.color = when {
                calibFlash -> colCyan
                activeZone == HitZone.TP_AIR_PRESET -> colText
                else -> colPurple
            }
            canvas.drawCircle(tpAirPresetCx, tpAirPresetCy, tpAirSideR, strokePaint)
            drawOrientationIcon(canvas, tpAirPresetCx, tpAirPresetCy, preset, if (calibFlash) colText else colCyan)
        }

        // Active touch finger ripples (only on TP_PAD)
        for ((fx, fy) in tpPoints) {
            fillPaint.color = Color.argb(65, Color.red(haloColor), Color.green(haloColor), Color.blue(haloColor))
            canvas.drawCircle(fx, fy, 28f, fillPaint)
            strokePaint.strokeWidth = 2.8f
            strokePaint.color = haloColor
            canvas.drawCircle(fx, fy, 28f, strokePaint)
        }

        // Bottom 3 direct mode selector circles (Magnet / Manual / Air Mouse)
        drawTpModeCircle(canvas, tpModeMagCx, tpModeMagCy, 0, tpSubmode == 0, activeZone == HitZone.TP_MODE_MAG, colCyan, true)
        drawTpModeCircle(canvas, tpModeManCx, tpModeManCy, 1, tpSubmode == 1, activeZone == HitZone.TP_MODE_MAN, colAmberLight, true)
        drawTpModeCircle(
            canvas, tpModeAirCx, tpModeAirCy, 2,
            tpSubmode == WatchAirMouse.SUBMODE_AIR_MOUSE,
            activeZone == HitZone.TP_MODE_AIR,
            colPurple,
            callbacks?.onAirMouseSupported() == true
        )
    }

    private fun drawTpModeCircle(
        canvas: Canvas,
        x: Float,
        y: Float,
        mode: Int,
        selected: Boolean,
        pressed: Boolean,
        accent: Int,
        enabled: Boolean
    ) {
        val bg = when {
            !enabled -> Color.argb(120, 17, 24, 39)
            selected && mode == 2 -> colPurpleFill
            selected -> Color.argb(95, Color.red(accent), Color.green(accent), Color.blue(accent))
            else -> colSurface
        }
        val bdr = when {
            !enabled -> colRingTrack
            pressed -> colText
            selected -> accent
            else -> colBorder
        }
        val icCol = when {
            !enabled -> colDotDim
            selected -> colText
            else -> accent
        }
        fillPaint.color = bg
        canvas.drawCircle(x, y, tpModeBtnR, fillPaint)
        strokePaint.strokeWidth = if (selected) 3.2f else 2.2f
        strokePaint.color = bdr
        canvas.drawCircle(x, y, tpModeBtnR, strokePaint)
        when (mode) {
            0 -> drawMagnetIcon(canvas, x, y, 0.72f, icCol)
            1 -> drawCursorArrowIcon(canvas, x, y, 0.72f, icCol)
            else -> drawCrosshairIcon(canvas, x, y, 16f, icCol, 3.4f)
        }
    }

    // =========================================================================
    // Giant Vector Icon Primitives
    // =========================================================================
    private fun drawGiantMicIcon(canvas: Canvas, x: Float, y: Float, color: Int) {
        // Total height ~94 px centered at (x, y)
        fillPaint.color = color
        canvas.drawRoundRect(x - 15f, y - 47f, x + 15f, y + 3f, 15f, 15f, fillPaint)
        strokePaint.color = color
        strokePaint.strokeWidth = 7f
        tmpRect.set(x - 27f, y - 24f, x + 27f, y + 20f)
        canvas.drawArc(tmpRect, 0f, 180f, false, strokePaint)
        canvas.drawLine(x, y + 20f, x, y + 41f, strokePaint)
        canvas.drawLine(x - 17f, y + 42f, x + 17f, y + 42f, strokePaint)
    }

    private fun drawLargeSpeakerIcon(canvas: Canvas, x: Float, y: Float, scale: Float, color: Int, muted: Boolean) {
        canvas.save()
        canvas.translate(x, y)
        canvas.scale(scale, scale)
        fillPaint.color = color
        tmpPath.reset()
        tmpPath.moveTo(-22f, -9f)
        tmpPath.lineTo(-10f, -9f)
        tmpPath.lineTo(3f, -21f)
        tmpPath.lineTo(3f, 21f)
        tmpPath.lineTo(-10f, 9f)
        tmpPath.lineTo(-22f, 9f)
        tmpPath.close()
        canvas.drawPath(tmpPath, fillPaint)

        strokePaint.color = color
        strokePaint.strokeWidth = 4.6f
        if (muted) {
            canvas.drawLine(10f, -9f, 25f, 9f, strokePaint)
            canvas.drawLine(25f, -9f, 10f, 9f, strokePaint)
        } else {
            tmpRect.set(-2f, -12f, 15f, 12f)
            canvas.drawArc(tmpRect, -55f, 110f, false, strokePaint)
            tmpRect.set(-6f, -20f, 25f, 20f)
            canvas.drawArc(tmpRect, -55f, 110f, false, strokePaint)
        }
        canvas.restore()
    }

    private fun drawToneSlidersIcon(canvas: Canvas, x: Float, y: Float, toneIdx: Int, color: Int) {
        // 3 vertical EQ tracks with movable bright knobs representing active preset
        val k0: Float; val k1: Float; val k2: Float
        when (toneIdx) {
            TtsDownlink.TONE_GRAVE -> { k0 = -10f; k1 = 7f; k2 = 10f }
            TtsDownlink.TONE_SUAVE -> { k0 = -6f; k1 = 10f; k2 = 7f }
            TtsDownlink.TONE_CLARA -> { k0 = 3f; k1 = 0f; k2 = -10f }
            else -> { k0 = -4f; k1 = 3f; k2 = 2f } // NATURAL
        }
        strokePaint.color = colDotDim
        strokePaint.strokeWidth = 3.2f
        canvas.drawLine(x - 13f, y - 15f, x - 13f, y + 15f, strokePaint)
        canvas.drawLine(x, y - 15f, x, y + 15f, strokePaint)
        canvas.drawLine(x + 13f, y - 15f, x + 13f, y + 15f, strokePaint)

        fillPaint.color = color
        canvas.drawCircle(x - 13f, y + k0, 4.8f, fillPaint)
        canvas.drawCircle(x, y + k1, 4.8f, fillPaint)
        canvas.drawCircle(x + 13f, y + k2, 4.8f, fillPaint)
    }

    private fun drawOutputModeIcon(canvas: Canvas, x: Float, y: Float, mode: Int, color: Int) {
        strokePaint.color = color
        strokePaint.strokeWidth = 3.2f
        when (mode) {
            Protocol.TTS_OUT_PC -> {
                // Monitor glyph
                tmpRect.set(x - 17f, y - 13f, x + 17f, y + 7f)
                canvas.drawRoundRect(tmpRect, 3f, 3f, strokePaint)
                canvas.drawLine(x, y + 7f, x, y + 15f, strokePaint)
                canvas.drawLine(x - 9f, y + 15f, x + 9f, y + 15f, strokePaint)
            }
            Protocol.TTS_OUT_BOTH -> {
                // Small watch + small PC side-by-side
                canvas.drawCircle(x - 10f, y, 8f, strokePaint)
                tmpRect.set(x + 2f, y - 9f, x + 20f, y + 7f)
                canvas.drawRoundRect(tmpRect, 2.5f, 2.5f, strokePaint)
                canvas.drawLine(x + 7f, y + 12f, x + 15f, y + 12f, strokePaint)
            }
            else -> {
                // Watch glyph
                canvas.drawCircle(x, y, 12f, strokePaint)
                canvas.drawLine(x - 5f, y - 18f, x + 5f, y - 18f, strokePaint)
                canvas.drawLine(x - 5f, y + 18f, x + 5f, y + 18f, strokePaint)
                canvas.drawLine(x, y - 6f, x, y, strokePaint)
                canvas.drawLine(x, y, x + 5f, y + 3f, strokePaint)
            }
        }
    }

    private fun drawCloseX(canvas: Canvas, x: Float, y: Float, r: Float, color: Int, sw: Float) {
        strokePaint.color = color
        strokePaint.strokeWidth = sw
        canvas.drawLine(x - r, y - r, x + r, y + r, strokePaint)
        canvas.drawLine(x + r, y - r, x - r, y + r, strokePaint)
    }

    private fun drawMagnetIcon(canvas: Canvas, x: Float, y: Float, scale: Float, color: Int) {
        canvas.save()
        canvas.translate(x, y)
        canvas.scale(scale, scale)
        strokePaint.color = color
        strokePaint.strokeWidth = 7.5f
        tmpRect.set(-16f, -10f, 16f, 20f)
        canvas.drawArc(tmpRect, 0f, 180f, false, strokePaint)
        canvas.drawLine(-16f, -16f, -16f, 5f, strokePaint)
        canvas.drawLine(16f, -16f, 16f, 5f, strokePaint)
        // Bright tips
        strokePaint.color = colText
        canvas.drawLine(-16f, -17f, -16f, -10f, strokePaint)
        canvas.drawLine(16f, -17f, 16f, -10f, strokePaint)
        canvas.restore()
    }

    private fun drawCursorArrowIcon(canvas: Canvas, x: Float, y: Float, scale: Float, color: Int) {
        canvas.save()
        canvas.translate(x, y)
        canvas.scale(scale, scale)
        tmpPath.reset()
        tmpPath.moveTo(-12f, -19f)
        tmpPath.lineTo(-12f, 17f)
        tmpPath.lineTo(-3f, 8f)
        tmpPath.lineTo(4f, 20f)
        tmpPath.lineTo(10f, 17f)
        tmpPath.lineTo(3f, 5f)
        tmpPath.lineTo(15f, 4f)
        tmpPath.close()
        fillPaint.color = color
        canvas.drawPath(tmpPath, fillPaint)
        strokePaint.color = colText
        strokePaint.strokeWidth = 1.6f
        canvas.drawPath(tmpPath, strokePaint)
        canvas.restore()
    }

    private fun drawCrosshairIcon(canvas: Canvas, x: Float, y: Float, r: Float, color: Int, sw: Float) {
        strokePaint.color = color
        strokePaint.strokeWidth = sw
        canvas.drawCircle(x, y, r * 0.65f, strokePaint)
        canvas.drawLine(x - r, y, x + r, y, strokePaint)
        canvas.drawLine(x, y - r, x, y + r, strokePaint)
    }

    private fun drawOrientationIcon(canvas: Canvas, x: Float, y: Float, preset: WatchAirMouse.OrientationPreset, color: Int) {
        strokePaint.color = color
        strokePaint.strokeWidth = 3.4f
        tmpRect.set(x - 16f, y - 16f, x + 16f, y + 16f)
        canvas.drawArc(tmpRect, -60f, 260f, false, strokePaint)
        // Arrow head on arc end
        tmpPath.reset()
        tmpPath.moveTo(x + 8f, y - 19f)
        tmpPath.lineTo(x + 15f, y - 12f)
        tmpPath.lineTo(x + 6f, y - 10f)
        fillPaint.color = color
        canvas.drawPath(tmpPath, fillPaint)
        // Center indicator shape matching preset (dot / horizontal bar / diagonal bar)
        when (preset) {
            WatchAirMouse.OrientationPreset.FACE_TO_USER -> {
                fillPaint.color = colText
                canvas.drawCircle(x, y, 4.5f, fillPaint)
            }
            WatchAirMouse.OrientationPreset.WRIST_SIDE -> {
                strokePaint.color = colText
                strokePaint.strokeWidth = 4f
                canvas.drawLine(x - 7f, y, x + 7f, y, strokePaint)
            }
            WatchAirMouse.OrientationPreset.RAW_TILT -> {
                strokePaint.color = colText
                strokePaint.strokeWidth = 4f
                canvas.drawLine(x - 6f, y + 6f, x + 6f, y - 6f, strokePaint)
            }
        }
    }

    // =========================================================================
    // Math & Haptics
    // =========================================================================
    private fun applyVolumeFromPoint(vx: Float, vy: Float, persist: Boolean) {
        var deg = Math.toDegrees(atan2((vy - cy).toDouble(), (vx - cx).toDouble())).toFloat()
        if (deg < 0f) deg += 360f
        var rel = deg - 150f
        if (rel < 0f) rel += 360f
        if (rel > 240f) {
            rel = if (rel > 300f) 0f else 240f
        }
        val pct = ((rel / 240f) * 100f).roundToInt().coerceIn(0, 100)
        if (pct > 0) volPrevNonZero = pct
        callbacks?.onVolumeSet(pct, persist)
    }

    private fun dist(x1: Float, y1: Float, x2: Float, y2: Float): Float =
        hypot(x2 - x1, y2 - y1)

    private fun wrap360(deg: Float): Float {
        var d = deg % 360f
        if (d < 0f) d += 360f
        return d
    }

    private fun pointToClockDeg(dx: Float, dy: Float): Float =
        wrap360(Math.toDegrees(atan2(dy.toDouble(), dx.toDouble())).toFloat() + 90f)

    private fun degToSlot(deg: Float, count: Int): Int {
        val sector = 360f / count
        var idx = floor((wrap360(deg) + sector * 0.5f) / sector).toInt() % count
        if (idx < 0) idx += count
        return idx
    }

    private fun hapticTick() {
        performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
        vibrator?.let {
            if (it.hasVibrator()) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    it.vibrate(VibrationEffect.createPredefined(VibrationEffect.EFFECT_TICK))
                } else {
                    it.vibrate(VibrationEffect.createOneShot(12L, 80))
                }
            }
        }
    }

    private fun hapticStrong() {
        vibrator?.let {
            if (it.hasVibrator()) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    it.vibrate(VibrationEffect.createPredefined(VibrationEffect.EFFECT_CLICK))
                } else {
                    it.vibrate(VibrationEffect.createOneShot(24L, 180))
                }
            }
        }
    }
}
