# Nota de Integración — Lector de Voz TTS (`0x30..0x3F`, UDP `18767`)

> **Estado actual (Fase 2 — integrado, pendiente de flash y reinicio por el coordinador):**
> - `pc_bridge/tts_reader.py` — modo resumen natural en español activado por defecto (`summary_mode=True`, sin leer nombres de archivos crudos, rutas, código, tablas, métricas ni opcodes).
> - `pc_bridge/antigravity_pad_bridge.py` — integrado en `ctrl_queue`, `_cleanup` y sincronización de estado en reconexión USB/Wi-Fi.
> - `main/USB_Composite/usb_composite.h` y `usb_composite.c` — opcodes `0x30..0x34`, `0x38`, `TX_MSG_VENDOR_TTS`, `usb_composite_send_tts_cmd` y getters.
> - `main/LVGL_UI/antigravity_ui.c` — botón circular dedicado `56×56` en `(292, 274)` con icono `LV_SYMBOL_VOLUME_MAX`/`STOP`/`PLAY` (`lv_font_montserrat_24`), tap corto para leer/detener y pulsación larga para ciclar voz (`0x34, 0xFF`).
> - `sdkconfig.defaults` / `PID 0x4006` — **no modificados**.
> - **NO flasheado ni reiniciado** desde este chat (pendiente del coordinador `f3637ba5-7659-419c-b7d2-78847556d934`).

---

## 1. Protocolo reservado (`0x30..0x3F`)

Sin colisiones con `0x01..0x14` (base), `0x20..0x2F` (Trackpad) ni `0xFE` (DFU remoto).

### ESP32-S3 -> PC (HID Vendor `MI_03` / UDP `18765`)
| Opcode | Constante | Payload | Acción |
|---|---|---|---|
| `0x30` | `CMD_TTS_TOGGLE` | `[0x30]` o `[0x30, mode]` | `mode=0` (defecto): si está `IDLE` lee el último mensaje; si está leyendo/cargando detiene. `mode=1`: pausa/reanuda |
| `0x31` | `CMD_TTS_STOP` | `[0x31]` | Detiene inmediatamente lectura y síntesis |
| `0x32` | `CMD_TTS_PAUSE` | `[0x32]` | Alterna `PLAYING <-> PAUSED` |
| `0x33` | `CMD_TTS_SET_OUTPUT` | `[0x33, out_mode]` | `0=pc`, `1=esp32` (PCM5101A UDP `18767`), `2=both` (sin byte 2: cicla) |
| `0x34` | `CMD_TTS_SET_VOICE` | `[0x34]` o `[0x34, idx]` | Cicla o fija índice de `SPANISH_VOICES` |

### PC -> ESP32-S3 (HID Vendor `MI_03` / UDP `18765`)
| Opcode | Constante | Payload | Significado |
|---|---|---|---|
| `0x38` | `CMD_TTS_STATE` | `[0x38, state, out_mode, voice_idx]` | `state`: `0=IDLE, 1=LOADING, 2=PLAYING, 3=PAUSED, 4=ERROR` |

### Downlink opcional de audio PC -> ESP32-S3 PCM5101A (UDP `18767`)
- **Puerto**: `18767` (ya abierto en Firewall de Windows).
- **Cabecera (6 bytes)**: `0xA5 0x5B seq_lo seq_hi rate_code flags`
  - Magic distinto al micrófono uplink (`0xA5 0x5A` en UDP `18766`).
  - `rate_code = 0`: `16000 Hz`, mono, `int16 LE`, frames de `320` muestras (`20 ms` = `640 B`, datagrama total `646 B`).
  - `flags`: `bit0` inicio de stream, `bit1` fin de stream.

---

## 2. Cambios exactos cuando termine el chat de Trackpad

### A) `pc_bridge/antigravity_pad_bridge.py` (~18 líneas)
1. Importar arriba:
   ```python
   from tts_reader import TtsReader, CMD_TTS_TOGGLE, CMD_TTS_STOP, CMD_TTS_PAUSE, CMD_TTS_SET_OUTPUT, CMD_TTS_SET_VOICE
   TTS_CMDS = (CMD_TTS_TOGGLE, CMD_TTS_STOP, CMD_TTS_PAUSE, CMD_TTS_SET_OUTPUT, CMD_TTS_SET_VOICE)
   ```
2. Dentro de `main()`, crear instancia y registrar cierre:
   ```python
   def _on_tts_state(state: int, out_mode: int, voice_idx: int):
       try:
           send_both(dev, udp_ctrl, bytes([0x38, state, out_mode, voice_idx]))
       except Exception:
           pass

   tts = TtsReader(
       output_mode="pc",  # Cambiar a "both" o "esp32" cuando exista driver PCM5101A
       dial_slots_path=SLOTS_FILE,
       on_state=_on_tts_state,
       on_log=lambda m: print(f"[TTS] {m}", flush=True),
   )
   atexit.register(tts.close)
   ```
   *(Opcional: al recibir `CMD_HELLO` en `udp_ctrl`, pasar `tts.set_esp_ip(udp_ctrl.peer_addr[0])`.)*
3. En el bucle `for data in incoming:`:
   ```python
   elif cmd in TTS_CMDS:
       if udp_ctrl.peer_addr is not None:
           tts.set_esp_ip(udp_ctrl.peer_addr[0])
       tts.handle_cmd(data, active_conv_id=mem.active_conv_id())
   ```
   *(Nota: `tts_reader.py` no bloquea el bucle principal; usa hilos internos con cancelación instantánea.)*
4. Al detectar reconexión USB/Wi-Fi (`last_sent_sig = None`), reenviar `tts.state_packet()` con `send_both(...)`.

### B) `main/USB_Composite/usb_composite.h` y `usb_composite.c` (~35 líneas)
- Añadir defines `0x30..0x34` y `0x38`.
- En `tx_msg_type_t`: añadir `TX_MSG_VENDOR_TTS` (transporta `slot = cmd`, `mode = arg`).
- En `usb_composite_on_vendor_rx()`:
  ```c
  } else if (cmd == CMD_TTS_STATE && len >= 4) {
      s_tts_state = data[1];
      s_tts_output_mode = data[2];
      s_tts_voice_idx = data[3];
  }
  ```
- Exportar:
  - `bool usb_composite_send_tts_cmd(uint8_t cmd, uint8_t arg);`
  - `uint8_t usb_composite_get_tts_state(void);`
  - `uint8_t usb_composite_get_tts_output_mode(void);`
  *(En `hid_sender_task`, `pkt[0] = msg.slot; pkt[1] = msg.mode; pkt_len = 2;` siguiendo el mismo patrón que `TX_MSG_VENDOR_SELECT`.)*

### C) `main/LVGL_UI/antigravity_ui.c` (botón dedicado sin solapamientos)
Coordenadas verificadas sobre la pantalla circular `412×412` (centro `206, 206`, anillo dial en `r >= 152`):
- **Propuesta recomendada**: botón circular **`52×52`** en el cuadrante inferior derecho `(x=294, y=276)` (`centro=(320, 302)`), o si el modo Trackpad ocupa esa zona, en el cuadrante superior derecho `(x=294, y=108)` (`centro=(320, 134)`):
  - No colisiona con `GRABAR` (`r=83` desde `(206,208)`), ni con `ENVIAR` (`x=296..380, y=166..250`), ni con `PARAR` (`x=129..283, y=298..346`), ni con la rueda lateral izquierda.
  - **Tap corto**: `usb_composite_send_tts_cmd(0x30, 0)` (inicia lectura o detiene al volver a tocar).
  - **Pulsación larga (600 ms)**: `usb_composite_send_tts_cmd(0x34, 0)` (ciclar voz) o `0x33` (cambiar salida PC / ESP32-S3 cuando el driver PCM5101A esté activo).
  - **Feedback visual desde `s_tts_state`**:
    - `0 (IDLE)`: borde slate, icono `LV_SYMBOL_VOLUME_MAX` en `COL_CYAN`.
    - `1 (LOADING)`: borde ámbar `COL_AMBER_LIGHT`, toast `"PREPARANDO VOZ..."`.
    - `2 (PLAYING)`: fondo `COL_CYAN_DARK`, borde `COL_CYAN`, icono `LV_SYMBOL_STOP`, toast `"LEYENDO..."`.
    - `3 (PAUSED)`: borde `COL_AMBER_LIGHT`, icono `LV_SYMBOL_PLAY`.
    - `4 (ERROR)`: borde `COL_RED_LIGHT`, toast `"SIN RESPUESTA"`.

### D) Opcional futuro: Driver altavoz `PCM5101A` (`main/SPK_Driver/spk_i2s.c`)
- Periférico libre: **`I2S_NUM_0`** (`mic_i2s.c` usa `I2S_NUM_1`).
- Pines placa Waveshare 1.46: `BCK = GPIO 48`, `LRCK/WS = GPIO 38`, `DIN = GPIO 47`.
- `16000 Hz`, `16-bit`, `I2S_SLOT_MODE_STEREO` (duplicar muestra mono a L y R) con ring-buffer de ~120 ms alimentado por una tarea UDP en puerto `18767` filtrando cabecera `0xA5 0x5B`.
- Si `flags & 0x02` o silencio > 150 ms, escribir ceros para evitar chasquidos.
