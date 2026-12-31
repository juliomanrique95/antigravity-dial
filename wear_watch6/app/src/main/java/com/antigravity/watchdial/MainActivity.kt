package com.antigravity.watchdial

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.wifi.WifiManager
import android.os.BatteryManager
import android.os.Bundle
import android.text.InputType
import android.view.WindowManager
import android.widget.EditText
import java.net.Inet4Address
import java.net.NetworkInterface

class MainActivity : Activity(), WatchConsoleView.Callbacks {

    private val reqRecordAudio = 1001
    private val prefsName = "agy_watch_prefs"
    private val keyHostIp = "host_ip"
    private val keyTtsVol = "tts_vol"
    private val keyTtsTone = "tts_tone"

    private lateinit var prefs: SharedPreferences
    private lateinit var consoleView: WatchConsoleView
    private lateinit var bridgeClient: BridgeClient
    private lateinit var audioUplink: AudioUplink
    private lateinit var ttsDownlink: TtsDownlink
    private lateinit var airMouse: WatchAirMouse
    private var pendingStartMicAfterGrant = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        volumeControlStream = AudioManager.STREAM_MUSIC

        prefs = getSharedPreferences(prefsName, Context.MODE_PRIVATE)
        val savedIp = prefs.getString(keyHostIp, Protocol.DEFAULT_HOST_IP) ?: Protocol.DEFAULT_HOST_IP
        val savedVol = prefs.getInt(keyTtsVol, 90)
        val savedTone = prefs.getInt(keyTtsTone, TtsDownlink.TONE_NATURAL)

        consoleView = WatchConsoleView(this).apply {
            callbacks = this@MainActivity
        }
        setContentView(consoleView)

        ttsDownlink = TtsDownlink(applicationContext, savedVol, savedTone)
        bridgeClient = BridgeClient(
            batteryProvider = { onBatteryPct() },
            onStateChanged = { st -> consoleView.updateBridgeState(st) }
        )
        audioUplink = AudioUplink(hostIpProvider = { bridgeClient.getHostIp() })
        airMouse = WatchAirMouse(
            context = applicationContext,
            onFrame = { flags, nFingers, dx, dy, sx, sy, pinch, x0, y0, speedU8, angleQ8 ->
                bridgeClient.sendTpFrame(flags, nFingers, dx, dy, sx, sy, pinch, x0, y0, speedU8, angleQ8)
            },
            onReticleUpdate = { nx, ny ->
                runOnUiThread { consoleView.setAirReticle(nx, ny) }
            }
        )

        bridgeClient.start(savedIp)
        ttsDownlink.start()
    }

    override fun onResume() {
        super.onResume()
        consoleView.requestFocus()
        bridgeClient.sendHelloNow()
    }

    override fun onPause() {
        consoleView.onActivityPaused()
        airMouse.stop()
        audioUplink.stop()
        bridgeClient.setAudioStreaming(false)
        super.onPause()
    }

    override fun onDestroy() {
        airMouse.stop()
        audioUplink.stop()
        bridgeClient.setAudioStreaming(false)
        ttsDownlink.stop()
        bridgeClient.shutdown()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == reqRecordAudio) {
            val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
            if (granted && pendingStartMicAfterGrant) {
                pendingStartMicAfterGrant = false
                // MUST notify bridge audioStreaming=true BEFORE sending Ctrl+M
                if (audioUplink.start()) {
                    bridgeClient.setAudioStreaming(true)
                    consoleView.setRecActiveFromPermissionGranted()
                }
            } else {
                pendingStartMicAfterGrant = false
                consoleView.showToast("PERMISO MIC REQUERIDO", 0xFFFCA5A5.toInt())
            }
        }
    }

    // ---- WatchConsoleView.Callbacks ----

    override fun onEnsureMicPermissionAndStart(): Boolean {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingStartMicAfterGrant = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), reqRecordAudio)
            return false
        }
        val ok = audioUplink.start()
        if (ok) bridgeClient.setAudioStreaming(true)
        return ok
    }

    override fun onSetMicMuted(muted: Boolean) {
        audioUplink.setMuted(muted)
        bridgeClient.setAudioStreaming(!muted)
    }

    override fun onStopMic() {
        audioUplink.stop()
        bridgeClient.setAudioStreaming(false)
    }

    override fun onBatteryPct(): Int {
        val bm = getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
        val pct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        return if (pct in 0..100) pct else 100
    }

    override fun onWatchIp(): String {
        try {
            val interfaces = NetworkInterface.getNetworkInterfaces() ?: return "?"
            while (interfaces.hasMoreElements()) {
                val nif = interfaces.nextElement()
                if (!nif.isUp || nif.isLoopback) continue
                val addrs = nif.inetAddresses
                while (addrs.hasMoreElements()) {
                    val addr = addrs.nextElement()
                    if (addr is Inet4Address && !addr.isLoopbackAddress) {
                        val ip = addr.hostAddress ?: continue
                        if (!ip.startsWith("169.254.")) return ip
                    }
                }
            }
        } catch (_: Exception) {
        }
        return runCatching {
            val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            @Suppress("DEPRECATION")
            val ipInt = wm?.connectionInfo?.ipAddress ?: 0
            if (ipInt == 0) "sin Wi-Fi" else "%d.%d.%d.%d".format(
                ipInt and 0xff, (ipInt shr 8) and 0xff, (ipInt shr 16) and 0xff, (ipInt shr 24) and 0xff
            )
        }.getOrDefault("?")
    }

    override fun onMicLevelPct(): Int = audioUplink.levelPct.get()

    override fun onTtsLevelPct(): Int = ttsDownlink.levelPct.get()

    override fun onTtsStreaming(): Boolean = ttsDownlink.streaming.get()

    override fun onVolumeGet(): Int = ttsDownlink.getVolume()

    override fun onVolumeSet(pct: Int, persist: Boolean) {
        ttsDownlink.setVolume(pct)
        if (persist) {
            prefs.edit().putInt(keyTtsVol, pct.coerceIn(0, 100)).apply()
        }
    }

    override fun onToneGet(): Int = ttsDownlink.getTonePreset()

    override fun onToneCycle(): Int {
        val next = (ttsDownlink.getTonePreset() + 1) % TtsDownlink.TONE_COUNT
        ttsDownlink.setTonePreset(next)
        prefs.edit().putInt(keyTtsTone, next).apply()
        bridgeClient.sendTtsSetTone(next)
        return next
    }

    override fun onSelectSlot(slot: Int) = bridgeClient.selectSlot(slot, 0)

    override fun onSwitchProject(direction: Int) = bridgeClient.switchProject(direction)

    override fun onStopAgent() = bridgeClient.stopAgent()

    override fun onSendKeyCombo(mod: Int, hidCode: Int) = bridgeClient.sendKeyCombo(mod, hidCode)

    override fun onSendKeyComboDelayed(mod: Int, hidCode: Int, delayMs: Long) =
        bridgeClient.sendKeyComboDelayed(mod, hidCode, delayMs)

    override fun onTtsToggle() = bridgeClient.sendTtsToggle(false)

    override fun onTtsCycleVoice() = bridgeClient.sendTtsCycleVoice()

    override fun onTtsCycleOutput() = bridgeClient.sendTtsCycleOutput()

    override fun onTpMode(active: Boolean, submode: Int) = bridgeClient.sendTpMode(active, submode, 0)

    override fun onTpFrame(
        flags: Int, nFingers: Int, dx: Int, dy: Int,
        sx: Int, sy: Int, pinch: Int, x0: Int, y0: Int,
        speedU8: Int, angleQ8: Int
    ) = bridgeClient.sendTpFrame(flags, nFingers, dx, dy, sx, sy, pinch, x0, y0, speedU8, angleQ8)

    override fun onTpGesture(gestureId: Int) = bridgeClient.sendTpGesture(gestureId)

    override fun onAirMouseSupported(): Boolean = airMouse.isSupported()

    override fun onAirMouseStart(): Boolean = airMouse.start()

    override fun onAirMouseStop() = airMouse.stop()

    override fun onAirMouseSetClutch(paused: Boolean) = airMouse.setClutch(paused)

    override fun onAirMouseSetDragging(dragging: Boolean) = airMouse.setDragging(dragging)

    override fun onAirMouseTapFreeze(durationMs: Long) = airMouse.onTapFreeze(durationMs)

    override fun onAirMouseZeroBias() = airMouse.zeroBiasNow()

    override fun onAirMouseCycleSens(): Float = airMouse.cycleSensitivity()

    override fun onAirMouseGetSens(): Float = airMouse.getSensitivity()

    override fun onAirMouseCyclePreset(): WatchAirMouse.OrientationPreset = airMouse.cycleOrientationPreset()

    override fun onAirMouseGetPreset(): WatchAirMouse.OrientationPreset = airMouse.getOrientationPreset()

    override fun onOpenEditIpDialog() {
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(bridgeClient.getHostIp())
            setSelection(text.length)
            setPadding(40, 24, 40, 24)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("IP de la laptop")
            .setView(input)
            .setPositiveButton("Guardar") { _, _ ->
                val ip = input.text.toString().trim().ifEmpty { Protocol.DEFAULT_HOST_IP }
                prefs.edit().putString(keyHostIp, ip).apply()
                bridgeClient.setHostIp(ip)
                consoleView.showToast("IP: $ip", 0xFF38BDF8.toInt())
            }
            .setNeutralButton("Por defecto") { _, _ ->
                prefs.edit().putString(keyHostIp, Protocol.DEFAULT_HOST_IP).apply()
                bridgeClient.setHostIp(Protocol.DEFAULT_HOST_IP)
                consoleView.showToast("IP: ${Protocol.DEFAULT_HOST_IP}", 0xFF38BDF8.toInt())
            }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    override fun onReconnectNow() = bridgeClient.sendHelloNow()
}
