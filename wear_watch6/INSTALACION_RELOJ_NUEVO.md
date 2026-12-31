# Guía de Instalación en un Reloj Samsung Galaxy Watch Nuevo

Esta guía explica cómo preparar, emparejar e instalar **Antigravity Dial** (`com.antigravity.watchdial`) en cualquier reloj **Samsung Galaxy Watch** con Wear OS (Watch 4, 5, 6, 6 Classic, 7, Ultra, etc.).

---

## 1. Requisitos previos en la PC (Windows)

- PC y reloj conectados a la **misma red Wi-Fi / LAN** (banda 2.4 GHz o 5 GHz sin aislamiento de clientes AP).
- **Android Platform Tools (`adb.exe`)** instalado:
  - Ruta esperada: `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe` (o `adb.exe` en el `PATH` / seleccionado manualmente en la app de escritorio).
- **Python 3.11+** en `%LOCALAPPDATA%\Programs\Python\Python311\` o disponible en el `PATH`.
- **VB-Audio Virtual Cable** instalado (`CABLE Input` / `CABLE Output`) para que el dictado inalámbrico desde el reloj entre como micrófono estándar en Windows.
- **Puente PC en ejecución**: `pc_bridge\antigravity_pad_bridge.py` escuchando en los puertos UDP:
  - `18765` (control, sincronización de chats, puntero/Air Mouse)
  - `18766` (micrófono desde el reloj hacia Windows)
  - `18767` (voz TTS desde Windows hacia la bocina del reloj)
- **APK compilado**:
  - `wear_watch6\app\build\outputs\apk\debug\app-debug.apk`
  - Si modificaste el código de `wear_watch6\`, compílalo primero desde `wear_watch6\` con `.\gradlew.bat assembleDebug`.
- **Firewall de Windows**: permitir tráfico UDP entrante en `18765`, `18766` y `18767` para `python.exe` (perfil `Privado` / `Público` según tu red Wi-Fi).

---

## 2. Preparar el reloj Samsung nuevo

1. En el reloj, conéctate a la **misma red Wi-Fi** que la PC (*Ajustes → Conexiones → Wi-Fi*).
   - Tip: mantén la pantalla del reloj activa o colócalo en el cargador durante la instalación para que el Wi-Fi no entre en ahorro de energía.
2. Activa las **Opciones de desarrollador**:
   - Ve a *Ajustes → Acerca del reloj → Información del software*.
   - Toca **7 veces** seguidas en **Versión de software** hasta ver el mensaje de que se activaron las opciones de desarrollador.
3. Activa la depuración inalámbrica:
   - Regresa a *Ajustes → Opciones de desarrollador*.
   - Activa **Depuración ADB**.
   - Entra en **Depuración inalámbrica** y actívala.
   - Anota la **IP y el puerto de conexión** que muestra la pantalla (ejemplo: `192.168.1.190:44727`).
4. Toca **Emparejar nuevo dispositivo**:
   - El reloj mostrará un **código Wi-Fi de 6 dígitos** y un **puerto de emparejamiento** distinto al de conexión (ejemplo: `192.168.1.190:41311`). Déjalo abierto mientras emparejas.

---

## 3. Instalación rápida con la App de Escritorio (recomendado)

1. Haz doble clic en [Emparejar_Reloj_Samsung.bat](../pc_bridge/Emparejar_Reloj_Samsung.bat).
2. Haz clic en **Buscar relojes en la red** para detectar automáticamente la IP y los puertos mediante `adb mdns services` (o escríbelos manualmente).
3. **Paso 1 — Emparejar**: ingresa el **código de 6 dígitos** y pulsa **Emparejar**.
4. **Paso 2 — Conectar**: verifica el **puerto de conexión** (la pantalla principal de *Depuración inalámbrica*) y pulsa **Conectar**. Comprueba que aparezca el modelo, versión Wear OS y batería del reloj.
5. **Paso 3 — Instalar y abrir**: confirma el archivo `app-debug.apk` y pulsa **Instalar y abrir App Antigravity**.
   - La herramienta instala la app (`-r -g`), concede el permiso de micrófono (`RECORD_AUDIO`) y la abre automáticamente en el reloj.
6. Pulsa **Verificar Firewall / Puente PC** si quieres confirmar que el puente `antigravity_pad_bridge.py` y los puertos UDP `18765–18767` están listos.

---

## 4. Alternativa manual por línea de comandos (PowerShell)

Si prefieres hacerlo sin la interfaz gráfica:

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
$apk = ".\wear_watch6\app\build\outputs\apk\debug\app-debug.apk"

# 1. Emparejar (usa IP, puerto de emparejamiento y codigo de 6 digitos)
& $adb pair 192.168.1.190:41311 301276

# 2. Conectar (usa IP y puerto principal de Depuracion inalambrica)
& $adb connect 192.168.1.190:44727
& $adb devices

# 3. Instalar, conceder microfono y abrir
& $adb -s 192.168.1.190:44727 install -r -g $apk
& $adb -s 192.168.1.190:44727 shell pm grant com.antigravity.watchdial android.permission.RECORD_AUDIO
& $adb -s 192.168.1.190:44727 shell am start -n com.antigravity.watchdial/.MainActivity
```

---

## 5. Configuración inicial y verificación en el reloj

1. **IP de la laptop**: en el reloj, toca la píldora superior **`WIFI · %`** / **`BUSC · %`** → **CAMBIAR IP LAPTOP** e introduce la IP LAN actual de tu PC (la app de escritorio te la muestra automáticamente).
   - Al enlazar, la píldora cambia a **`WIFI · %`** en verde y muestra tus chats sincronizados.
2. **Cambio automático de micrófono (PC vs Reloj)**:
   - Cuando el reloj está en reposo, el puente deja activo el **micrófono de la PC** (`Realtek`).
   - Cuando pulsas **GRABAR** en el reloj, el puente cambia automáticamente al **micrófono virtual del reloj** (`CABLE Output`) y envía `Ctrl+M`.
   - Al **PAUSAR**, **ENVIAR** o **PARAR**, el puente devuelve el micrófono a la PC.
   - Si haces clic con el mouse en la PC mientras el reloj no está enviando audio, el puente asegura que quede seleccionado el micrófono de la PC.
3. **Bisel/corona física**:
   - Por defecto gira para **subir y bajar el historial** del chat activo (`SCROLL`).
   - Toca el botón **BISEL** (o mantenlo pulsado mientras giras) para cambiar de chat (`CHATS`).
4. **Puntero (Trackpad + Air Mouse)**:
   - Toca el icono de **Trackpad** en el reloj para ciclar entre `MAGNETICO`, `MANUAL` y `AIR MOUSE` (giroscopio/rotación).
5. **Voz TTS**:
   - Toca el icono de bocina para escuchar la última respuesta; mantenlo pulsado para abrir el anillo de volumen y cambiar voz/salida.

---

## 6. Poner la app de primera en el reloj

- **Desde el reloj (One UI Watch)**: abre el cajón de apps, mantén pulsado el icono de **Antigravity Dial** (`IA` + teclado) y arrástralo hasta la **primera posición** (arriba a la izquierda).
- **Desde el teléfono (app Galaxy Wearable)**: *Ajustes del reloj → Pantalla de aplicaciones → Reordenar* y mueve **Antigravity Dial** al principio.
- Al terminar, **desactiva** *Depuración inalámbrica* si no vas a instalar nada más (ahorra batería).

---

## 7. Diagnóstico rápido de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `adb pair` falla o se queda esperando | Código vencido o reloj salió de la pantalla de emparejamiento | Vuelve a abrir *Emparejar nuevo dispositivo* y usa el nuevo puerto y código de 6 dígitos |
| `adb connect` dice `refused` | Usaste el puerto de emparejamiento en vez del de conexión | Usa el puerto que aparece en la pantalla principal de *Depuración inalámbrica* |
| El reloj muestra `BUSC · %` | IP de la PC incorrecta, otra Wi-Fi o Firewall bloqueando UDP | Verifica IP en la píldora `WIFI · %`, confirma que `antigravity_pad_bridge.py` esté activo y revisa Firewall UDP `18765–18767` |
| Graba pero no escribe en el chat | Falta `VB-Audio Virtual Cable` o Antigravity no tiene el foco | Instala/verifica `CABLE Input/Output` y deja la ventana de Antigravity visible en el PC |
| Se usa el mic del reloj al clicar en el PC | Versión antigua del puente o reloj quedó enviando audio | Reinicia `antigravity_pad_bridge.py` actualizado y confirma que el reloj no esté en `GRABANDO` |
| No aparece el puntero `AIR MOUSE` | Watch sin giroscopio o app desactualizada | Usa `MAGNETICO`/`MANUAL` táctil o reinstala el último `app-debug.apk` |
