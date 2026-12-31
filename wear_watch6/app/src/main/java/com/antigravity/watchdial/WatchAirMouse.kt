package com.antigravity.watchdial

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.SystemClock
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * IMU Air Mouse pointer controller for Galaxy Watch 6 Classic.
 *
 * Mirrors the ESP32-S3 QMI8658 inertial pipeline:
 *  - World-frame yaw/pitch using TYPE_GAME_ROTATION_VECTOR gravity (fallback: TYPE_ACCELEROMETER)
 *  - Continuous stationary gyro zero-bias auto-calibration
 *  - Adaptive One-Euro filtering (steady slow aim, crisp fast flicks)
 *  - 2D radial deadzone with quadratic soft knee + smoothstep ballistic curve
 *  - Wrist clutch pause, 90 ms tap-freeze, and drag flag forwarding
 *
 * Emits frames compatible directly with WatchConsoleView.Callbacks.onTpFrame /
 * Protocol.buildTpFrame (submode = SUBMODE_AIR_MOUSE = 2, TP_FLAG_MANUAL_REQ).
 */
class WatchAirMouse(
    context: Context,
    private val onFrame: (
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
    ) -> Unit,
    private val onReticleUpdate: ((normX: Float, normY: Float) -> Unit)? = null
) : SensorEventListener {

    enum class OrientationPreset(val label: String) {
        FACE_TO_USER("FRONTAL"),
        WRIST_SIDE("LATERAL"),
        RAW_TILT("DIRECTO")
    }

    companion object {
        const val SUBMODE_AIR_MOUSE = 2
        const val DEFAULT_TAP_FREEZE_MS = 90L

        private const val RAD_TO_DEG = (180.0 / PI).toFloat()
        private const val TWO_PI = (2.0 * PI).toFloat()

        private val SENS_PRESETS = floatArrayOf(1.0f, 1.4f, 1.8f, 2.4f, 3.0f)

        // Adaptive One-Euro filter constants
        private const val ONE_EURO_MIN_CUTOFF_HZ = 1.8f
        private const val ONE_EURO_BETA = 0.045f
        private const val ONE_EURO_D_CUTOFF_HZ = 1.0f

        // Stationary gyro zero-bias auto-calibration
        private const val STILL_DPS = 3.2f
        private const val STILL_MIN_NS = 250_000_000L
        private const val BIAS_ALPHA = 0.035f

        // 2D radial deadzone + smoothstep ballistic curve
        private const val RADIAL_DZ_DPS = 0.85f
        private const val RADIAL_KNEE_DPS = 3.20f
        private const val BASE_GAIN_MIN = 1.35f
        private const val BASE_GAIN_MAX = 3.25f
        private const val BALLISTIC_REF_DPS = 110.0f
        private const val MAX_STEP_PX = 96f

        private const val CENTER_COORD = 240
    }

    private class OneEuro {
        var init = false
        var xPrev = 0f
        var dxPrev = 0f

        fun reset() {
            init = false
            xPrev = 0f
            dxPrev = 0f
        }

        private fun alpha(cutoffHz: Float, dtS: Float): Float {
            val tau = 1f / (TWO_PI * cutoffHz)
            return 1f / (1f + tau / dtS)
        }

        fun apply(x: Float, dtS: Float): Float {
            if (!init) {
                init = true
                xPrev = x
                dxPrev = 0f
                return x
            }
            val aD = alpha(ONE_EURO_D_CUTOFF_HZ, dtS)
            val dx = (x - xPrev) / dtS
            val edx = aD * dx + (1f - aD) * dxPrev
            dxPrev = edx

            val cutoff = ONE_EURO_MIN_CUTOFF_HZ + ONE_EURO_BETA * abs(edx)
            val a = alpha(cutoff, dtS)
            val y = a * x + (1f - a) * xPrev
            xPrev = y
            return y
        }
    }

    private val sensorManager =
        context.applicationContext.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
    private val gyroSensor: Sensor? = sensorManager?.getDefaultSensor(Sensor.TYPE_GYROSCOPE)
    private val rotVecSensor: Sensor? =
        sensorManager?.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
    private val accelSensor: Sensor? =
        if (rotVecSensor == null) sensorManager?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) else null

    private val rotMatrix = FloatArray(9)

    @Volatile
    private var running = false
    @Volatile
    private var clutchPaused = false
    @Volatile
    private var dragging = false
    @Volatile
    private var freezeUntilMs = 0L
    @Volatile
    private var sensitivity = 1.8f
    @Volatile
    private var preset = OrientationPreset.FACE_TO_USER
    @Volatile
    private var invertX = false
    @Volatile
    private var invertY = false
    @Volatile
    private var zeroRequested = false

    // Unit gravity vector in device/screen coordinates
    private var gravInit = false
    private var gx = 0f
    private var gy = 0f
    private var gz = 1f

    // Gyro bias in dps
    private var biasX = 0f
    private var biasY = 0f
    private var biasZ = 0f
    private var lastRawX = 0f
    private var lastRawY = 0f
    private var lastRawZ = 0f
    private var stillSinceNs = 0L
    private var lastGyroNs = 0L

    private val euroH = OneEuro()
    private val euroV = OneEuro()
    private var remX = 0f
    private var remY = 0f

    @Volatile
    private var reticleX = 0f
    @Volatile
    private var reticleY = 0f

    fun isSupported(): Boolean = sensorManager != null && gyroSensor != null

    fun isRunning(): Boolean = running

    fun isClutchPaused(): Boolean = clutchPaused

    fun getSensitivity(): Float = sensitivity

    fun setSensitivity(value: Float) {
        sensitivity = value.coerceIn(0.4f, 3.5f)
    }

    fun cycleSensitivity(): Float {
        var nextIdx = 0
        for (i in SENS_PRESETS.indices) {
            if (SENS_PRESETS[i] > sensitivity + 0.05f) {
                nextIdx = i
                break
            }
        }
        sensitivity = SENS_PRESETS[nextIdx]
        return sensitivity
    }

    fun getOrientationPreset(): OrientationPreset = preset

    fun setOrientationPreset(newPreset: OrientationPreset) {
        preset = newPreset
        resetFilters()
    }

    fun cycleOrientationPreset(): OrientationPreset {
        val values = OrientationPreset.values()
        preset = values[(preset.ordinal + 1) % values.size]
        resetFilters()
        return preset
    }

    fun setInvert(invX: Boolean, invY: Boolean) {
        invertX = invX
        invertY = invY
        resetFilters()
    }

    fun getReticleNormalized(): Pair<Float, Float> = reticleX to reticleY

    fun setClutch(paused: Boolean) {
        clutchPaused = paused
        if (paused) {
            remX = 0f
            remY = 0f
        }
    }

    fun setDragging(isDragging: Boolean) {
        dragging = isDragging
    }

    fun onTapFreeze(durationMs: Long = DEFAULT_TAP_FREEZE_MS) {
        freezeUntilMs = SystemClock.elapsedRealtime() + durationMs.coerceAtLeast(0L)
        remX = 0f
        remY = 0f
    }

    fun zeroBiasNow() {
        zeroRequested = true
    }

    fun start(): Boolean {
        val sm = sensorManager ?: return false
        val gyro = gyroSensor ?: return false
        if (running) return true

        resetFilters()
        clutchPaused = false
        dragging = false
        lastGyroNs = 0L

        val ok = sm.registerListener(this, gyro, SensorManager.SENSOR_DELAY_GAME)
        if (!ok) return false

        rotVecSensor?.let { sm.registerListener(this, it, SensorManager.SENSOR_DELAY_GAME) }
        accelSensor?.let { sm.registerListener(this, it, SensorManager.SENSOR_DELAY_GAME) }
        running = true
        return true
    }

    fun stop() {
        if (!running) return
        running = false
        clutchPaused = false
        dragging = false
        sensorManager?.unregisterListener(this)
        resetFilters()
        reticleX = 0f
        reticleY = 0f
        onReticleUpdate?.invoke(0f, 0f)
    }

    private fun resetFilters() {
        euroH.reset()
        euroV.reset()
        remX = 0f
        remY = 0f
        stillSinceNs = 0L
        lastGyroNs = 0L
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
        // Not needed for continuous gyro pointer tracking
    }

    override fun onSensorChanged(event: SensorEvent) {
        if (!running) return

        when (event.sensor.type) {
            Sensor.TYPE_GAME_ROTATION_VECTOR -> {
                SensorManager.getRotationMatrixFromVector(rotMatrix, event.values)
                // World +Z (up) expressed in device coords is row 2; gravity is opposite or aligned
                val ux = -rotMatrix[6]
                val uy = -rotMatrix[7]
                val uz = -rotMatrix[8]
                val n = sqrt(ux * ux + uy * uy + uz * uz)
                if (n > 0.25f) {
                    gx = ux / n
                    gy = uy / n
                    gz = uz / n
                    gravInit = true
                }
            }

            Sensor.TYPE_ACCELEROMETER -> {
                val ax = event.values[0]
                val ay = event.values[1]
                val az = event.values[2]
                val n = sqrt(ax * ax + ay * ay + az * az)
                if (n in 7.5f..12.2f) {
                    val ux = -ax / n
                    val uy = -ay / n
                    val uz = -az / n
                    if (!gravInit) {
                        gx = ux; gy = uy; gz = uz
                        gravInit = true
                    } else {
                        gx = 0.85f * gx + 0.15f * ux
                        gy = 0.85f * gy + 0.15f * uy
                        gz = 0.85f * gz + 0.15f * uz
                        val gn = sqrt(gx * gx + gy * gy + gz * gz)
                        if (gn > 0.1f) {
                            gx /= gn; gy /= gn; gz /= gn
                        }
                    }
                }
            }

            Sensor.TYPE_GYROSCOPE -> handleGyroSample(event)
        }
    }

    private fun handleGyroSample(event: SensorEvent) {
        val tsNs = event.timestamp
        if (lastGyroNs == 0L) {
            lastGyroNs = tsNs
            return
        }
        var dtS = (tsNs - lastGyroNs) / 1_000_000_000.0f
        lastGyroNs = tsNs
        if (dtS < 0.002f || dtS > 0.08f) dtS = 0.02f

        val rawX = event.values[0] * RAD_TO_DEG
        val rawY = event.values[1] * RAD_TO_DEG
        val rawZ = event.values[2] * RAD_TO_DEG
        lastRawX = rawX
        lastRawY = rawY
        lastRawZ = rawZ

        if (zeroRequested) {
            zeroRequested = false
            biasX = rawX; biasY = rawY; biasZ = rawZ
            resetFilters()
            return
        }

        val isStill = abs(rawX - biasX) < STILL_DPS &&
            abs(rawY - biasY) < STILL_DPS &&
            abs(rawZ - biasZ) < STILL_DPS
        if (isStill) {
            if (stillSinceNs == 0L) {
                stillSinceNs = tsNs
            } else if ((tsNs - stillSinceNs) >= STILL_MIN_NS) {
                biasX = (1f - BIAS_ALPHA) * biasX + BIAS_ALPHA * rawX
                biasY = (1f - BIAS_ALPHA) * biasY + BIAS_ALPHA * rawY
                biasZ = (1f - BIAS_ALPHA) * biasZ + BIAS_ALPHA * rawZ
            }
        } else {
            stillSinceNs = 0L
        }

        val wx = rawX - biasX
        val wy = rawY - biasY
        val wz = rawZ - biasZ

        var rawH: Float
        var rawV: Float
        when (preset) {
            OrientationPreset.FACE_TO_USER -> {
                rawH = if (gravInit) (wx * gx + wy * gy + wz * gz) else -wz
                rawV = -wx
            }
            OrientationPreset.WRIST_SIDE -> {
                rawH = if (gravInit) (wx * gx + wy * gy + wz * gz) else -wz
                rawV = -wy
            }
            OrientationPreset.RAW_TILT -> {
                rawH = -wz
                rawV = -wx
            }
        }

        if (invertX) rawH = -rawH
        if (invertY) rawV = -rawV

        val fh = euroH.apply(rawH, dtS)
        val fv = euroV.apply(rawV, dtS)

        val normX = (fh / 75f).coerceIn(-1f, 1f)
        val normY = (fv / 75f).coerceIn(-1f, 1f)
        reticleX = normX
        reticleY = normY
        onReticleUpdate?.invoke(normX, normY)

        if (clutchPaused || SystemClock.elapsedRealtime() < freezeUntilMs) {
            remX = 0f
            remY = 0f
            return
        }

        val mag = hypot(fh, fv)
        if (mag <= RADIAL_DZ_DPS) return

        val effMag = if (mag < RADIAL_KNEE_DPS) {
            val kt = (mag - RADIAL_DZ_DPS) / (RADIAL_KNEE_DPS - RADIAL_DZ_DPS)
            (mag - RADIAL_DZ_DPS) * kt
        } else {
            mag - RADIAL_DZ_DPS
        }

        val scale = effMag / mag
        val vx = fh * scale
        val vy = fv * scale

        val t = (effMag / BALLISTIC_REF_DPS).coerceIn(0f, 1f)
        val sCurve = t * t * (3f - 2f * t)
        val pxPerDeg = (BASE_GAIN_MIN + (BASE_GAIN_MAX - BASE_GAIN_MIN) * sCurve) * sensitivity

        val px = (vx * dtS * pxPerDeg).coerceIn(-MAX_STEP_PX, MAX_STEP_PX)
        val py = (vy * dtS * pxPerDeg).coerceIn(-MAX_STEP_PX, MAX_STEP_PX)

        remX += px
        remY += py
        val dx = remX.toInt()
        val dy = remY.toInt()
        remX -= dx.toFloat()
        remY -= dy.toFloat()

        if (dx != 0 || dy != 0) {
            val step = hypot(dx.toFloat(), dy.toFloat())
            val speedU8 = ((step / (dtS * 1000f)) * 100f).roundToInt().coerceIn(10, 255)
            val angNorm = ((atan2(dy.toDouble(), dx.toDouble()) + PI) / (2.0 * PI))
            val angleQ8 = (angNorm * 255.0).roundToInt().coerceIn(0, 255)
            val flags = Protocol.TP_FLAG_TOUCH_ACTIVE or
                Protocol.TP_FLAG_MANUAL_REQ or
                (if (dragging) Protocol.TP_FLAG_DRAGGING else 0)

            onFrame(flags, 1, dx, dy, 0, 0, 0, CENTER_COORD, CENTER_COORD, speedU8, angleQ8)
        }
    }
}
