# Antigravity Dial — Reloj Wear OS + Puente Windows

Control remoto inalámbrico para **Antigravity** en Windows desde un reloj **Samsung Galaxy Watch** con Wear OS (Watch 4, 5, 6, 6 Classic, 7, Ultra, etc.).

Con esta integración puedes:
- **Dictar por voz** desde el micrófono del reloj hacia la PC (con cambio automático entre el micrófono de la PC y el micrófono virtual del reloj).
- **Cambiar y navegar chats** (bisel/corona para hacer `SCROLL` o cambiar `CHATS`).
- **Controlar el puntero** con Trackpad táctil (`MAGNETICO`, `MANUAL`) y **`AIR MOUSE`** (giroscopio/muñeca).
- **Escuchar respuestas por voz (TTS)** en la bocina del reloj o en la PC.

> **Nota:** Esta guía está pensada para **instalación directa en un reloj propio desde este repositorio** (no es una app publicada en Google Play). Si quieres modificar el código o adaptarlo, haz una **bifurcación (Fork)** en GitHub (ver [Paso 5](#paso-5--cómo-hacer-cambios-fork--bifurcación)).

---

## Qué incluye este repositorio

| Carpeta | Contenido | ¿Necesario para el reloj? |
| :--- | :--- | :--- |
| `wear_watch6/` | Código fuente Android/Wear OS (`com.antigravity.watchdial`), guía detallada y **APK debug precompilado** listo para instalar en `wear_watch6/app/build/outputs/apk/debug/app-debug.apk`. | **Sí** |
| `pc_bridge/` | App de escritorio para emparejar e instalar en el reloj (`Emparejar_Reloj_Samsung.bat` / `watch_pair_app.py`), puente Windows (`start_bridge.bat` / `antigravity_pad_bridge.py`), motor magnético, entrada Windows, TTS y `requirements.txt`. | **Sí** |
| `main/`, `cad/`, `CMakeLists.txt`, `partitions.csv`, `dependencies.lock`, `sdkconfig*` | Firmware y diseño CAD del controlador físico **ESP32-S3** opcional. | **No** (solo si también usas el hardware ESP32-S3) |

---

## Requisitos previos en la PC (Windows 10/11)

1. **Red Wi-Fi compartida**: PC y reloj deben estar en la **misma red Wi-Fi / LAN** (sin aislamiento de clientes AP).
2. **Python 3.11 o superior** (con `pip` y Tkinter, incluidos en el instalador oficial de [python.org](https://www.python.org/downloads/)). Al instalar, marca la casilla **"Add python.exe to PATH"**.
3. **Dependencias de Python** (ejecutar desde la raíz del repositorio en PowerShell o CMD):
   ```powershell
   pip install -r pc_bridge\requirements.txt
   ```
4. **Android Platform Tools (`adb.exe`)**: descárgalo directamente desde [Google (SDK Platform Tools)](https://developer.android.com/tools/releases/platform-tools) **sin necesidad de instalar Android Studio**.
   - Descomprímelo en una ruta fácil (por ejemplo `%LOCALAPPDATA%\Android\Sdk\platform-tools\`), añádelo al `PATH` o selecciónalo manualmente con el botón de examinar dentro de la app de escritorio.
5. **VB-Audio Virtual Cable** ([vb-audio.com/Cable](https://vb-audio.com/Cable/)): necesario para que el micrófono del reloj aparezca como un micrófono real en Windows (`CABLE Input` / `CABLE Output`).
   - Tras instalarlo, **reinicia la PC** si Windows todavía no muestra el dispositivo en *Configuración → Sistema → Sonido*.
6. **Antigravity** instalado y abierto en Windows.

---

## Paso 1 — Preparar el reloj (guía para enseñar al asistente)

Pide a quien va a instalarlo que siga estos pasos directamente en su Samsung Galaxy Watch:

1. **Conectar a la misma Wi-Fi**:
   - En el reloj ve a *Ajustes → Conexiones → Wi-Fi* y conéctalo a la **misma red** que la PC.
   - *Consejo:* mantén la pantalla encendida o pon el reloj en su cargador durante todo el proceso para que no suspenda el Wi-Fi.
2. **Activar Opciones de desarrollador**:
   - Ve a *Ajustes → Acerca del reloj → Información del software*.
   - Toca **7 veces seguidas** sobre **Versión de software** hasta ver el mensaje de que las *Opciones de desarrollador* están activadas.
3. **Activar Depuración ADB e inalámbrica**:
   - Vuelve a *Ajustes → Opciones de desarrollador*.
   - Activa **Depuración ADB**.
   - Entra en **Depuración inalámbrica** y actívala.
4. **Anotar los DOS puertos distintos (muy importante)**:
   - **Puerto de conexión** (pantalla principal de *Depuración inalámbrica*): verás algo como `192.168.1.190:44727`. Este sirve para **Conectar** en el Paso 2.
   - **Puerto de emparejamiento + código Wi-Fi de 6 dígitos**: toca **Emparejar nuevo dispositivo**. Verás un **código de 6 dígitos** (ej. `301276`) y **otro puerto distinto** (ej. `192.168.1.190:41311`). **Deja esa pantalla abierta en el reloj** hasta que el emparejamiento termine en la PC.

---

## Paso 2 — Instalar la app en el reloj con la App de Escritorio

1. En Windows, haz doble clic en `pc_bridge\Emparejar_Reloj_Samsung.bat`.
2. **Verifica `adb.exe`**: si la app no lo detecta automáticamente, pulsa el botón para seleccionar la carpeta/archivo `adb.exe` que descargaste.
3. Pulsa **Buscar relojes en la red** para detectar IP y puertos mediante mDNS (si no aparece, escríbelos manualmente).
4. **Subpaso 1 — Emparejar**: introduce la **IP**, el **puerto de emparejamiento** y el **código de 6 dígitos** (con la pantalla *Emparejar nuevo dispositivo* abierta en el reloj) y pulsa **Emparejar**.
5. **Subpaso 2 — Conectar**: vuelve a la pantalla principal de *Depuración inalámbrica* en el reloj, comprueba el **puerto de conexión** y pulsa **Conectar**. Debería aparecer el modelo, la versión de Wear OS y la batería.
6. **Subpaso 3 — Instalar y abrir**: verifica que esté seleccionado el archivo `wear_watch6\app\build\outputs\apk\debug\app-debug.apk` y pulsa **Instalar y abrir App Antigravity**.
   - La app de escritorio instala el APK (`-r -g`), concede el permiso de micrófono (`RECORD_AUDIO`) y abre la aplicación automáticamente en el reloj.

*(Alternativa por PowerShell y más detalles en [wear_watch6/INSTALACION_RELOJ_NUEVO.md](wear_watch6/INSTALACION_RELOJ_NUEVO.md).)*

---

## Paso 3 — Arrancar el puente en la PC y abrir Firewall

1. Haz doble clic en `pc_bridge\start_bridge.bat` y déjalo abierto en segundo plano.
   - Escucha en tres puertos UDP:
     - `18765`: control, sincronización de chats, puntero / Air Mouse.
     - `18766`: audio de micrófono desde el reloj hacia `CABLE Input`.
     - `18767`: audio TTS desde Windows hacia la bocina del reloj.
2. Si aparece la alerta de **Firewall de Windows**, permite el acceso en tu red (Privada / Pública según corresponda).
3. Si el reloj no logra conectar, abre PowerShell **como Administrador** y ejecuta:
   ```powershell
   New-NetFirewallRule -DisplayName "Antigravity Dial UDP (18765-18767)" `
     -Direction Inbound -Protocol UDP -LocalPort 18765-18767 -Action Allow -Profile Private,Domain
   ```
   *(Si Windows clasificó tu Wi-Fi doméstica como **Pública**, cambia la red a Privada o incluye `Public` en `-Profile`.)*
4. También puedes usar el botón **Verificar Firewall / Puente PC** dentro de `Emparejar_Reloj_Samsung.bat`.

---

## Paso 4 — Conectar el reloj a la PC por Wi-Fi y verificar todo

1. Revisa la **IP LAN de tu PC** (la muestra `Emparejar_Reloj_Samsung.bat` o puedes obtenerla ejecutando `ipconfig` en PowerShell → *Dirección IPv4* de tu adaptador Wi-Fi).
2. En el reloj (con la app **Antigravity Dial** abierta), toca la píldora superior (**`BUSC · %`** o **`WIFI · %`**) → **CAMBIAR IP LAPTOP** → escribe la IP de la PC.

### Checklist de verificación final
- [ ] La píldora superior cambia a **`WIFI · %`** en verde y aparecen los chats sincronizados de Antigravity.
- [ ] **Dictado por voz**: al pulsar **GRABAR**, el puente cambia automáticamente al micrófono virtual (`CABLE Output`) y envía `Ctrl+M`. Al **PAUSAR**, **ENVIAR** o **PARAR**, devuelve el micrófono físico a la PC.
- [ ] **Bisel / corona física**: por defecto desplaza el historial del chat (`SCROLL`). Toca el botón **BISEL** (o mantenlo pulsado mientras giras) para cambiar de chat (`CHATS`).
- [ ] **Puntero**: toca el icono de Trackpad para alternar entre **`MAGNETICO`**, **`MANUAL`** y **`AIR MOUSE`**.
- [ ] **Voz TTS**: toca el icono de bocina para escuchar la última respuesta; mantenlo pulsado para abrir el anillo de volumen y cambiar voz/salida.

### Consejos post-instalación
- **Acceso rápido:** en el reloj (One UI Watch), abre el cajón de apps, mantén pulsado **Antigravity Dial** y arrástralo al primer lugar (o reordénalo desde la app *Galaxy Wearable* en el teléfono).
- **Ahorro de batería y seguridad:** una vez instalada y probada la app, **desactiva** *Depuración inalámbrica* en *Opciones de desarrollador* (la app sigue funcionando normalmente por Wi-Fi).

---

## Paso 5 — Cómo hacer cambios (Fork / Bifurcación)

Si el asistente (u otra persona) necesita adaptar algo a su entorno o proponer mejoras:

1. En GitHub, pulsa el botón **Fork** (arriba a la derecha) para crear su propia copia del repositorio.
2. Clona su bifurcación y crea una rama para sus cambios:
   ```powershell
   git clone https://github.com/<SU-USUARIO>/<NOMBRE-REPO>.git
   cd <NOMBRE-REPO>
   git checkout -b mis-cambios
   ```
3. Si modifica scripts de `pc_bridge/`, solo tiene que reiniciar `start_bridge.bat`.
4. Si modifica el código Kotlin/XML del reloj en `wear_watch6/`, para compilar un nuevo APK necesita **JDK 17**, **Android SDK** (API 36) y un archivo `wear_watch6/local.properties` con la ruta de su SDK:
   ```properties
   sdk.dir=C\:\\Users\\<USUARIO>\\AppData\\Local\\Android\\Sdk
   ```
   Luego compila desde `wear_watch6\`:
   ```powershell
   cd wear_watch6
   .\gradlew.bat assembleDebug
   ```
   El nuevo APK se generará en `wear_watch6\app\build\outputs\apk\debug\app-debug.apk`.
5. Cuando los cambios estén listos, puede subirlos a su Fork (`git push`) y, si quiere compartirlos de vuelta, abrir un **Pull Request**.

---

## Solución rápida de problemas

| Síntoma | Causa probable | Solución |
| :--- | :--- | :--- |
| `adb pair` falla o se queda esperando | Código vencido o se cerró la ventana en el reloj | Abre de nuevo *Emparejar nuevo dispositivo* y usa el nuevo puerto y código de 6 dígitos |
| `adb connect` devuelve `refused` | Se usó el puerto de emparejamiento en lugar del de conexión | Usa el puerto que sale en la pantalla principal de *Depuración inalámbrica* |
| El reloj se queda en `BUSC · %` | IP incorrecta, redes Wi-Fi distintas, aislamiento AP o Firewall | Revisa la IP en la píldora superior, confirma que `start_bridge.bat` siga abierto y revisa el Firewall (UDP `18765–18767`) |
| Graba pero no dicta en Antigravity | Falta `VB-Audio Virtual Cable` o Antigravity no tiene el foco | Instala `VB-Audio Virtual Cable` (reinicia la PC si no aparece `CABLE Output`) y mantén visible la ventana de Antigravity |
| No se escucha TTS en el reloj | Firewall bloqueando UDP `18767` o salida TTS en modo `PC` | Permite UDP `18767` en Firewall y revisa el menú de volumen/salida (mantener pulsado el icono de bocina) |
| El emparejador no encuentra `adb.exe` | Platform Tools no está en la ruta por defecto ni en `PATH` | Descarga Platform Tools y selecciona `adb.exe` manualmente dentro de `Emparejar_Reloj_Samsung.bat` |
