# Galaxy Watch 6 Classic (`com.antigravity.watchdial`) — Design Specification

> Target renderer: `WatchConsoleView.kt` (Android Canvas, virtual `480×480` coordinate space, circular AMOLED `R = 240`, center `(240, 240)`, safe drawable boundary `r_safe = 232`).
> Launcher icon delivered at `wear_watch6/app/src/main/res/drawable/ic_launcher.xml` (`108dp × 108dp`, self-contained vector with `aapt:attr` gradients, compatible with `minSdk = 30`, `compileSdk = 36`, `android:icon` and `android:roundIcon`).

---

## 1. Visual Direction & Color Palette

Inspired by `com.julio.watchinput` (*"AI · Control de voz"*): true OLED black outer bezel framing a refined midnight circular console, anchored by a **central radial orb wrapped in a multi-layer aurora wave halo** (cyan → sky → electric blue → indigo → violet → magenta).

| Token | Hex | Usage |
| :--- | :--- | :--- |
| `COL_OLED_BLACK` | `#000000` | Outside the `r=240` disc (zero power on AMOLED) |
| `COL_BASE` | `#060A13` | Circular watch face background (`r=240`) |
| `COL_SURFACE` | `#111827` | Satellite pill & circular button fills (inactive) |
| `COL_SURFACE_ALT` | `#131B2E` | Elevated cards, overlays, title pill fill |
| `COL_BORDER` | `#26354D` | Default button / pill border |
| `COL_BORDER_STRONG` | `#334155` | Pressed-adjacent / overlay card border |
| `COL_TEXT` | `#F8FAFC` | Primary crisp text & active icons |
| `COL_TEXT_DIM` | `#94A3B8` | Secondary labels, inactive toast, hints |
| `COL_DOT_DIM` | `#475569` | Inactive slot dots on perimeter |
| `COL_RING_TRACK` | `#182235` | Background track for `DIAL_RING` |
| **Aurora Stop 0 / 6** | `#22D3EE` | Cyan highlight (0° / 360°) |
| **Aurora Stop 1** | `#38BDF8` | Sky cyan (60°) |
| **Aurora Stop 2** | `#3B82F6` | Electric blue (120°) |
| **Aurora Stop 3** | `#6366F1` | Indigo (180°) |
| **Aurora Stop 4** | `#A855F7` | Violet (240°) |
| **Aurora Stop 5** | `#EC4899` | Magenta (300°) |
| **IDLE Orb Fill** | `#0F2038` → `#0A1424` | Radial gradient inside `BTN_REC` (center → edge) |
| **IDLE Orb Rim** | `#38BDF8` | Crisp border (`strokeWidth = 2.5f`) |
| **GRABANDO Orb Fill** | `#B91C1C` → `#7F1D1D` | Radial gradient inside `BTN_REC` when recording |
| **GRABANDO Orb Rim** | `#FCA5A5` | Active recording border (`strokeWidth = 3.5f`) |
| **PAUSADO Orb Fill** | `#B45309` → `#78350F` | Radial gradient inside `BTN_REC` when paused |
| **PAUSADO Orb Rim** | `#FCD34D` | Paused border (`strokeWidth = 3.2f`) |
| **BISEL_CHATS Accent** | `#A855F7` / `#4C1D95` | Purple highlight on `BTN_BEZEL_MODE`, badge & ring (paired with `#38BDF8` slot dot) |
| **ENVIAR Fill / Rim** | `#059669` / `#34D399` | Contextual send button (`#34D399` fill + `#F8FAFC` rim flash for `260ms`) |
| **PARAR Fill / Rim** | `#7F1D1D` / `#F87171` | Contextual stop pill when `bridgeState.agentWorking` |
| **ONLINE Status** | `#34D399` / `#059669` | Live dot & pill rim when bridge is connected |
| **OFFLINE / WARN** | `#FCD34D` / `#D97706` | Searching bridge, TTS loading, paused state |
| **TRACKPAD: Magnetic** | `#38BDF8` | Trackpad halo & mode pill |
| **TRACKPAD: Manual** | `#FCD34D` | Manual cursor halo & mode pill |
| **AIR MOUSE** | `#A855F7` | Gyro/air pointer mode (`WatchAirMouse.kt`) halo & mode pill |

---

## 2. Exact Geometry (`480×480` Virtual Space, `cx = 240, cy = 240`)

All interactive elements lie strictly inside the inner edge of the perimeter ring (`r_inner_ring = 224.0`). The physical bezel ring spans `r = 224.0..232.0`, leaving an `8 px` hardware anti-bezel safety margin inside `R = 240`.

| Element ID | Shape & Exact Bounds | Size | Corner / Radius | Hit-Test Margin | Max `r` from `(240,240)` | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `DIAL_RING` | Circle `(240, 240), r=228` | `456×456` | `stroke = 6` (SCROLL) / `8` (CHATS) | Rim drag `r ≥ 175` | `232.00` | Outer edge `232`, inner edge `224` |
| `STATUS_PILL` | `RectF(176, 26, 304, 52)` | `128×26` | Pill `r = 13` | `+6 px` | `220.37` | Live dot + `WIFI · 97%` / `BUSC · 97%` |
| `BTN_PREV` | `RectF(100, 62, 138, 96)` | `38×34` | Pill `r = 17` | `+3 px H / +6 px V` | `219.61` | Chevron `<` (`onSwitchProject(0)`) |
| `BTN_CHAT_TITLE` | `RectF(144, 62, 336, 96)` | `192×34` | Pill `r = 17` | `+3 px H / +6 px V` | `196.34` | Active chat / project title (ellipsized) |
| `BTN_NEXT` | `RectF(342, 62, 380, 96)` | `38×34` | Pill `r = 17` | `+3 px H / +6 px V` | `219.61` | Chevron `>` (`onSwitchProject(1)`) |
| `TOAST_LINE` | Centered `(240, 112)` | max `230×18` | Text only `13.5 px` | None | `~172.0` | Ephemeral state/toast feedback |
| `BTN_REC` | Circle `(240, 224), r=64` | `128×128` | `recR = 64` | `+4 px` | `80.00` (orb) / `106.00` (halo crest) | Aurora wave halo: base `r=76`, idle `76..80`, active crest `r_max=90` |
| `BTN_BEZEL_MODE` | Circle `(80, 224), r=34` | `68×68` | `r = 34` | `+8 px` | `194.80` | Left flank (9 o'clock): tap toggles `SCROLL ↔ CHATS`; press-and-hold rotates `CHATS` momentarily |
| `BTN_SEND` | Circle `(400, 224), r=38` | `76×76` | `r = 38` | `+8 px` | `198.80` | Right flank (3 o'clock): **contextual**, visible only when `shouldShowSend()` |
| `BTN_TRACKPAD` | Circle `(116, 338), r=32` | `64×64` | `r = 32` | `+8 px` | `190.05` | Bottom-left (7:30): opens Trackpad / Air Mouse overlay |
| `BTN_TTS` | Circle `(364, 338), r=32` | `64×64` | `r = 32` | `+8 px` | `190.05` | Bottom-right (4:30): tap = TTS toggle, long-press `420ms` = Volume overlay |
| `BTN_STOP` | `RectF(170, 334, 310, 382)` | `140×48` | Pill `r = 24` | `+6 px` | `150.65` | Bottom-center: **contextual**, visible only when `bridgeState.agentWorking` |
| `BEZEL_STATUS_BADGE` | `RectF(158, 396, 322, 426)` | `164×30` | Pill `r = 15` | `+6 px` | `198.66` | Always visible 6 o'clock pill: `BISEL: SCROLL` or `BISEL: CHATS` (mirrors tap & hold) |

### Typography (Virtual `480×480` px)
- `STATUS_PILL`: `14f` bold (`WIFI · 97%`)
- `BTN_CHAT_TITLE`: `15f` bold, `TextUtils.TruncateAt.END`, `maxWidth = 172f`
- `TOAST_LINE`: `13.5f` bold, `maxWidth = 230f`
- `BTN_REC` label: `14f` bold (`GRABAR` / `GRABANDO` / `EN PAUSA`) at `y = recCy + 27f`; mic/eq/pause icon centered at `y = recCy - 12f`
- `BTN_BEZEL_MODE`: crisp dial/scroll glyph centered at `y = 216f`, short micro-label `SCROLL` / `CHATS` (`11.5f` bold) at `y = 241f`
- `BTN_SEND`: checkmark centered at `y = 214f`, label `ENVIAR` (`13f` bold) at `y = 240f`
- `BTN_STOP`: `8×8` square (`r=2`) + `PARAR` (`15f` bold)
- `BEZEL_STATUS_BADGE`: `12.5f` bold (`BISEL: SCROLL` / `BISEL: CHATS`) with `6 px` colored status dot

---

## 3. Mathematical Zero-Collision Verification

### 3.1 Boundary Clearance Inside `r_inner_ring = 224.0` (`r_safe = 232.0`)

| Element | Farthest Critical Point from `(240, 240)` | Exact Formula | Max `r` | Clearance to `r=224` | Clearance to `r=232` |
| :--- | :--- | :--- | ---: | ---: | ---: |
| `STATUS_PILL` | Cap center `(291, 39)`, `r=13` | `√(51² + 201²) + 13` | `220.37` | `3.63 px` | `11.63 px` |
| `BTN_PREV` / `BTN_NEXT` | Cap center `(117, 79)`, `r=17` | `√(123² + 161²) + 17` | `219.61` | `4.39 px` | `12.39 px` |
| `BTN_CHAT_TITLE` | Cap center `(319, 79)`, `r=17` | `√(79² + 161²) + 17` | `196.34` | `27.66 px` | `35.66 px` |
| `BTN_REC` (orb / max halo) | Bottom crest `(240, 314)` | `\|224 - 240\| + 90` | `106.00` | `118.00 px` | `126.00 px` |
| `BTN_BEZEL_MODE` | Center `(80, 224)`, `r=34` | `√(160² + 16²) + 34` | `194.80` | `29.20 px` | `37.20 px` |
| `BTN_SEND` | Center `(400, 224)`, `r=38` | `√(160² + 16²) + 38` | `198.80` | `25.20 px` | `33.20 px` |
| `BTN_TRACKPAD` / `BTN_TTS` | Center `(116, 338)`, `r=32` | `√(124² + 98²) + 32` | `190.05` | `33.95 px` | `41.95 px` |
| `BTN_STOP` | Cap center `(286, 358)`, `r=24` | `√(46² + 118²) + 24` | `150.65` | `73.35 px` | `81.35 px` |
| `BEZEL_STATUS_BADGE` | Cap center `(307, 411)`, `r=15` | `√(67² + 171²) + 15` | `198.66` | `25.34 px` | `33.34 px` |

### 3.2 Pairwise Neighbor Clearances (Visual & Hit-Test)

| Pair | Exact Distance / Axis Gap | Visual Edge Gap | Remaining Gap After Hit Pad |
| :--- | :--- | ---: | ---: |
| `STATUS_PILL` ↔ `BTN_CHAT_TITLE` | Vertical `62 - 52` | `10.00 px` | `0.00 px` (use `+4px` bottom on status / `+4px` top on title) |
| `BTN_PREV` ↔ `BTN_CHAT_TITLE` | Horizontal `144 - 138` | `6.00 px` | `0.00 px` (with `+3px H` each, disjoint) |
| `BTN_CHAT_TITLE` ↔ `BTN_NEXT` | Horizontal `342 - 336` | `6.00 px` | `0.00 px` (with `+3px H` each, disjoint) |
| `BTN_CHAT_TITLE` ↔ `TOAST_LINE` | Vertical `~105 - 96` | `~9.00 px` | Non-interactive toast |
| `TOAST_LINE` ↔ `BTN_REC` halo max | Vertical `134 - 119` | `~15.00 px` | Non-interactive toast |
| `BTN_BEZEL_MODE` ↔ `BTN_REC` (orb / crest) | Center dist `160.00` | `62.00 px` (orb) / `36.00 px` (crest) | `50.00 px` (orb) |
| `BTN_SEND` ↔ `BTN_REC` (orb / crest) | Center dist `160.00` | `58.00 px` (orb) / `32.00 px` (crest) | `46.00 px` (orb) |
| `BTN_BEZEL_MODE` ↔ `BTN_TRACKPAD` | `√(36² + 114²) = 119.55` | `53.55 px` | `37.55 px` |
| `BTN_SEND` ↔ `BTN_TTS` | `√(36² + 114²) = 119.55` | `49.55 px` | `33.55 px` |
| `BTN_TRACKPAD` / `BTN_TTS` ↔ `BTN_REC` | `√(124² + 114²) = 168.44` | `72.44 px` (orb) / `46.44 px` (crest) | `60.44 px` (orb) |
| `BTN_STOP` ↔ `BTN_REC` (orb / crest) | Vertical `334 - 288` / `334 - 314` | `46.00 px` (orb) / `20.00 px` (crest) | `36.00 px` (orb) |
| `BTN_STOP` ↔ `BTN_TRACKPAD` / `BTN_TTS` | `√(78² + 20²) = 80.52` | `24.52 px` | `10.52 px` |
| `BTN_STOP` ↔ `BEZEL_STATUS_BADGE` | Vertical `396 - 382` | `14.00 px` | `2.00 px` |
| `BEZEL_STATUS_BADGE` ↔ `BTN_TRACKPAD` / `BTN_TTS` | `√(57² + 73²) = 92.62` | `45.62 px` | `31.62 px` |

**Result:** Zero geometric overlaps and zero hit-zone collisions across all `480×480` virtual elements. Note: prioritize `BTN_STATUS_PILL`, `BTN_PREV`, `BTN_CHAT_TITLE`, `BTN_NEXT`, `BTN_BEZEL_MODE`, `BTN_SEND`, `BTN_TRACKPAD`, `BTN_TTS`, `BTN_STOP`, `BEZEL_STATUS_BADGE`, and `BTN_REC` ahead of `DIAL_RIM` in `hitTest()`.

---

## 4. Aurora Wave Halo Rendering Algorithm (60 FPS, Zero Alloc in `onDraw`)

Centered on `(recCx = 240f, recCy = 224f)`. Pre-allocate in `WatchConsoleView` fields/init:
- `auroraPath = Path()`
- `auroraMatrix = Matrix()`
- `auroraShader = SweepGradient(recCx, recCy, intArrayOf(cyan, sky, blue, indigo, violet, magenta, cyan), floatArrayOf(0f, 0.16f, 0.34f, 0.52f, 0.70f, 0.86f, 1f))`
- `auroraGlowPaint` (`STROKE`, `strokeWidth = 10f`, `alpha = 45` idle / `85` active, `setShader(auroraShader)`)
- `auroraWavePaints[3]` (`STROKE`, `strokeWidth = 2.4f / 2.8f / 3.2f`, `alpha = 140 / 185 / 235`, `setShader(auroraShader)`)
- `recFillShaderIdle`, `recFillShaderActive`, `recFillShaderPaused` (`RadialGradient` centered at `(240, 212)`, `r = 72`)

### Harmonic Wave Equation
Sample `N = 72` evenly spaced angles `θ_i = (2π * i) / N` (`i = 0..71`):

```kotlin
r(θ) = rBase + Σ_k A_k * sin(f_k * θ + ω_k * t + φ_k)
```

Clamp `r(θ)` to `[recR + 5f, 90f]` (`69f..90f`) so crests never cross into neighboring buttons (`min clearance ≥ 20 px`). Build a single closed `Path` per loop (with `moveTo` / `lineTo` / `close()` — smooth enough at 72 segments for a `r=76` circle on a 480 px panel, zero `Path` allocations).

### Layer Parameters (3 Overlapping Loops + Soft Glow Pass)

| Layer | `rBase` | Frequencies `(f₁, f₂)` | Speed `(ω₁, ω₂)` | Phase Offset `φ` | Idle `A` (px) | Active `A` (px, `level ∈ 0..1`) | Stroke / Alpha |
| :--- | ---: | :--- | :--- | ---: | ---: | :--- | :--- |
| Glow pass (uses Loop 0 path) | `76f` | `(3, 5)` | `(0.60, -0.45)` | `0.00` | `(1.6, 0.9)` | `(3.5 + 6.5*lvl, 1.8 + 3.2*lvl)` | `10f` / `45` (idle), `85` (rec) |
| Loop 0 (Outer crisp) | `77f` | `(3, 5)` | `(0.60, -0.45)` | `0.00` | `(1.8, 1.0)` | `(3.8 + 6.5*lvl, 2.0 + 3.0*lvl)` | `3.2f` / `235` |
| Loop 1 (Mid counter) | `75.5f` | `(4, 2)` | `(-0.75, 0.50)` | `1.15` | `(1.4, 0.8)` | `(3.0 + 5.2*lvl, 1.6 + 2.6*lvl)` | `2.8f` / `185` |
| Loop 2 (Inner shimmer) | `74f` | `(5, 3)` | `(0.95, 0.65)` | `2.35` | `(1.1, 0.7)` | `(2.4 + 4.0*lvl, 1.4 + 2.2*lvl)` | `2.4f` / `140` |

### Rotation & State Behavior
- **`IDLE`**: Slow serene breathing (`t += 0.03f` per frame at ~30–60 FPS or ~18–20 FPS low-power ambient), `auroraMatrix.setRotate(t * 14f, recCx, recCy)`, `auroraShader.setLocalMatrix(auroraMatrix)`, amplitude kept subtle (`r = 74..80`).
- **`GRABANDO`**: Smooth `lvl` envelope (`attack = 0.70`, `decay = 0.82` on `callbacks.onMicLevelPct()`), faster rotation (`t * 46f`), higher amplitude up to `r_max = 90`, subtle red tint aura beneath the orb (`#DC2626` at `alpha=55`), plus 5 live vertical equalizer bars inside the orb.
- **`PAUSADO`**: Freeze wave animation, collapse amplitude to calm flat ring (`A = 0.6px`), swap shader or draw single warm amber ring (`#FCD34D` / `#D97706`, `alpha=200`) with a subtle `95°` progress arc.
- **`BISEL_CHATS` active**: Keep central orb as-is; illuminate perimeter `DIAL_RING` at `strokeWidth = 8f` with violet-cyan highlight (`#A855F7` arc + `#38BDF8` active slot dot).

### Performance Rules
- **Zero object allocations** inside `onDraw` (reuse `auroraPath`, `auroraMatrix`, `tmpRect`, `Paint`s, pre-built `SweepGradient`/`RadialGradient`).
- Re-use pre-computed `cosTable[72]` / `sinTable[72]` arrays to avoid trig inside the 72-point loop.
- Frame pacing: `16–33 ms` (`30–60 FPS`) during `GRABANDO` / `TTS_PLAYING`; `50–80 ms` gentle drift during `IDLE` (optional pause when screen dimmed/ambient).

---

## 5. Bezel / Crown State Machine & Interaction Contract

### 5.1 Bezel Mode Enum
```kotlin
enum class BezelMode { SCROLL, CHATS }
```
Default on launch: **`BezelMode.SCROLL`**.

### 5.2 Mode Transitions
1. **Tap** on `BTN_BEZEL_MODE` `(80, 224)` **or** `BEZEL_STATUS_BADGE` `(158, 396, 322, 426)`:
   - Toggles `SCROLL ↔ CHATS` with haptic tick (`hapticTick()`).
   - Toast: `BISEL: CHATS` (`#A855F7`) or `BISEL: SCROLL` (`#38BDF8`).
   - In `CHATS` toggle mode, auto-revert back to `SCROLL` after `6000 ms` of inactivity (no bezel rotation) so the crown always safely defaults to conversation scroll.
2. **Press-and-hold** on `BTN_BEZEL_MODE` **or** `BEZEL_STATUS_BADGE` **while rotating the bezel**:
   - On `ACTION_DOWN` after `180 ms` (or immediately on first bezel step while finger is still down): enters momentary `CHATS` mode (`momentaryChatsHeld = true`).
   - Each bezel step cycles `dialPreviewSlot = (base + dir + count) % count` and shows the slot title toast.
   - On `ACTION_UP` / `ACTION_CANCEL`: if the bezel rotated while held, commits `callbacks?.onSelectSlot(dialPreviewSlot)` and **immediately reverts to `BezelMode.SCROLL`**.
3. **Direct perimeter rim drag** (`hitZone == DIAL_RIM`, `r ≥ 175`):
   - Always available as a touch fallback for switching chats (keeps existing `dialEngaged` behavior and commits on release).
4. **Overlays override**:
   - `OverlayMode.VOLUME`: bezel adjusts volume `±5%` (unchanged).
   - `OverlayMode.TRACKPAD`: bezel emits 2-finger scroll `sy = -dir * 14` (unchanged), or cursor tilt scale in Air Mouse mode.

### 5.3 Action Mapping per Bezel Mode
- **`BezelMode.SCROLL`** (default):
  - CW step (`+1`): scroll down (`KEY_PAGE_DOWN` or fine scroll event), toast `BAJAR CHAT ▼` (`#38BDF8`), brief `320 ms` cyan arc pulse on the right/bottom perimeter of `DIAL_RING`.
  - CCW step (`-1`): scroll up (`KEY_PAGE_UP` or fine scroll event), toast `SUBIR CHAT ▲` (`#38BDF8`), brief `320 ms` cyan arc pulse on the left/top perimeter of `DIAL_RING`.
- **`BezelMode.CHATS`**:
  - CW / CCW step: cycles `dialPreviewSlot` across `0..slotCount-1`, updates highlighted `#A855F7` sector arc and `#38BDF8` enlarged dot (`r=6.5`) on `DIAL_RING`, haptic tick, toast with slot title, and commits on `340 ms` debounce (`bezelCommitRunnable`).

---

## 6. Screen States Summary

| State | Central Orb & Halo | Perimeter `DIAL_RING` | Left (`BTN_BEZEL_MODE`) | Right (`BTN_SEND`) | Bottom Center (`BTN_STOP`) | Bottom Badge |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`IDLE`** | Deep navy radial orb, cyan rim, mic icon, `GRABAR`, calm aurora waves (`r=74..80`) | Subtle track (`6px`) + active slot dot | Slate fill, cyan scroll icon, `SCROLL` | Hidden (unless draft text exists) | Hidden (unless `agentWorking`) | `BISEL: SCROLL` (`#38BDF8` dot) |
| **`GRABANDO`** | Red radial orb, `#FCA5A5` rim, 5 live EQ bars, `GRABANDO`, audio-reactive aurora waves (`r=74..90`) | Same as active bezel mode | Active (can scroll or hold for chats) | **Visible** (`#059669`, `ENVIAR`) | Visible only if `agentWorking` | Active bezel mode |
| **`PAUSADO`** | Amber radial orb, `#FCD34D` rim, pause bars, `EN PAUSA`, calm amber ring (`95°` arc) | Same as active bezel mode | Active | **Visible** (`ENVIAR`) | Visible only if `agentWorking` | Active bezel mode |
| **`BISEL_CHATS`** | Unchanged (can stay idle/rec/paused) | Thickened `8px`, `#A855F7` active arc + enlarged `#38BDF8` slot dot + slot dots | **Violet fill (`#4C1D95`)**, `#A855F7` rim, `CHATS` | Contextual | Contextual | `BISEL: CHATS` (`#A855F7` rim & dot) |
| **`TRACKPAD / AIR`** | Full-screen dot-grid overlay (no orb) | `6px` full halo: `#38BDF8` (Magnetic), `#FCD34D` (Manual), `#A855F7` (Air Mouse) | — | — | `TP_CLOSE` top pill (`VOLVER`) + `TP_MODE` bottom pill cycling **`MAGNETICO` → `MANUAL` → `AIR MOUSE`** | — |

### Trackpad + `WatchAirMouse.kt` Overlay Rects (`480×480`)
- **`TP_CLOSE` (top pill)**: `RectF(162, 34, 318, 76)` (`156×42`, pill `r=21`), red dot indicator if `recState == ACTIVE`, label `VOLVER`.
- **Center feedback**: mode title at `(240, 228)` (`22f` bold, halo color: `MAGNETICO` / `MANUAL` / `AIR MOUSE` / `ARRASTRE` / `ZOOM` / `SCROLL 2D`) + 1-line hint at `(240, 260)` (`14f` `#94A3B8`):
  - Magnetic / Manual: `"1 dedo: mover · 2: scroll"`
  - Air Mouse (`WatchAirMouse.kt`): `"Mueve la muñeca · Toca = clic"` (shows live subtle crosshair reticle at `(240, 192)` drifting with tilt delta).
- **`TP_MODE` (bottom pill)**: `RectF(136, 392, 344, 434)` (`208×42`, pill `r=21`), cycles `MAGNETICO` → `MANUAL` → `AIR MOUSE`. Max `r` from `(240, 240)` = `√(83² + 173²) + 21 = 212.88 < 224`.
- **Touchpad gesture hints**: active finger ripple circles (`r=26`, fill alpha `65`, stroke `2.5f` in halo color). In Air Mouse mode, a single tap triggers Left Click, double tap Double Click, and hold-and-tilt triggers Drag.
