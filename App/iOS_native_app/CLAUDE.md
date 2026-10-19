# CLAUDE.md: OpenGut Live for iOS / iPadOS (visionOS later)

Native Swift app that connects to OpenGut boards over Bluetooth LE: control the board's modes and show the live microphone signal. A Flutter Android app already exists and is the behavioural reference. The firmware is the source of truth for the protocol.

Work from verified facts. Where this file says "verify", check it (against the firmware source, Apple docs, or on hardware) before building on it, and say so if it turns out wrong.

## Scope

### In scope (v1)
1. Scan, connect, disconnect OpenGut boards.
2. Access the board through its GATT service (discovery, notifications, writes).
3. Switch mode: Record / Loopback / Playback.
4. Start and stop the selected mode.
5. Live view: two scrolling waveform plots, ambient (environment) mic and body (gut) mic.

### Later (design for it, do not build yet)
- SD card file browser and file selection (opcodes `0x20`, `0x21`).
- Phone-to-actuator audio streaming (opcodes `0x30`-`0x32`, characteristic Audio In).
- Setting the board clock (`0x40`). Cheap to add: the Android app sends it on every connect so recordings get date/time names.
- visionOS UI, Android-side parity features.

### Constraints
- Minimise external libraries. v1 uses none: Apple frameworks only (SwiftUI, CoreBluetooth, Foundation). Do not add a BLE library, and do not add a charting library (see "Live plot").
- BLE role is central only. visionOS supports the central role but not the peripheral role (Apple engineer on the developer forums).
- Target iPhone and iPad first, structured so a visionOS destination can be added later. Keep BLE and signal code free of UI types.

## Architecture

Only `OGBLETransport.swift` imports CoreBluetooth. Everything else is plain Swift so it can be unit-tested without hardware.

| File | Responsibility |
|---|---|
| `OGProtocol.swift` | Foundation only. UUIDs, opcodes, command builders, parsers for Status / Audio / Response packets, error mapping. No state. |
| `OGBLETransport.swift` | CoreBluetooth wrapper for one peripheral: connect, discover, subscribe, write, MTU diagnostic. Exposes `AsyncStream`s (audio packets, status, responses) instead of delegate callbacks. |
| `OGDeviceManager.swift` | Owns the single `CBCentralManager` (scanning, connection state) and one transport/device object per peripheral, keyed by `CBPeripheral.identifier`. Must support several boards at once. Exposes device list and per-device state to the UI. |
| `LiveSignalBuffer.swift` | Rolling 5 s buffer per channel, fed by audio packets, with dropped-packet detection. |
| `WaveformView.swift` | The two-plot live view (SwiftUI `Canvas`). |
| Views | Device list / connect, mode controls, live view. Thin; no protocol knowledge. |

Rules:
- Use async/await and `AsyncStream`. Do not leak `CBPeripheral` or delegate protocols outside the transport.
- Commands are request/response: send `[opcode][request id][args]`, then wait for the matching Response by opcode + request id, with a timeout (Android uses 8 s).
- UI state comes from the Status characteristic, not from assuming a command worked. The board's buttons and the app control the same state, and every change is pushed on Status.
- Unit-test `OGProtocol.swift` with byte fixtures (Status v2, Audio packets of several lengths, Response entries).

Android reference mapping (the user will supply the Android project): `lib/opengut_ble.dart` -> `OGProtocol` + `OGBLETransport` + `OGDeviceManager`; `lib/audio_buffer.dart` -> `LiveSignalBuffer`; `lib/waveform_painter.dart` -> `WaveformView`; `lib/live_tab.dart` -> mode controls and live view; `lib/main.dart` -> scanning and connecting. Port behaviour, not code structure. Do not use or copy `flutter_blue_plus` (it has licensing terms for commercial use).

## Platform setup
- `Info.plist` must contain `NSBluetoothAlwaysUsageDescription`. Without it the app crashes on first CoreBluetooth use and App Store Connect can reject the build. Apple lists the key as available on visionOS 1.0+.
- Create `CBCentralManager` once (in `OGDeviceManager`); the permission prompt appears then.
- Test BLE on physical devices. Do not rely on the simulator.
- Deployment targets: decide in Xcode; CoreBluetooth central is available from iOS 13 / visionOS 1.0.
- Foreground use only for v1. Do not design around background BLE.

## BLE protocol (verified against firmware `ble.c` and `Firmware/README.md`)

The board advertises as `OpenGUT-XXXX`. The scan response carries the 128-bit service UUID. Scan filtered by service UUID; if a board is not found that way, fall back to the `OpenGUT-` name prefix (verify on hardware). The firmware allows one connection per board (`CONFIG_BT_MAX_CONN=1`), so a second phone cannot connect while one is.

Service `4f470001-7e2b-4c5e-9b3a-2d6f70656e47`. Other UUIDs share the suffix `-7e2b-4c5e-9b3a-2d6f70656e47`:

| Characteristic | UUID prefix | Properties | Content |
|---|---|---|---|
| Audio | `4f470002` | notify | live stream |
| Control | `4f470003` | write, write w/o response | commands |
| Status | `4f470004` | read, notify (every 1 s and on every change) | device state |
| Response | `4f470005` | notify | command replies |
| Audio In | `4f470006` | write w/o response | phone -> actuator audio (later) |

All values are little-endian.

### Connection sequence (as the Android app does it)
1. Connect, discover the OpenGut service and its five characteristics (fail clearly if one is missing).
2. Subscribe to Response, Status, then Audio notifications.
3. Read Status once and publish it.
4. (Later) send `0x40` set-clock.
5. Log `peripheral.maximumWriteValueLength(for: .withoutResponse)` as the MTU diagnostic. iOS cannot request an MTU; it negotiates automatically.

### Control and Response
- Control write: `[u8 opcode][u8 request id][args]`. Request ids cycle 1...255. A bare single byte `0x01` / `0x02` is also accepted by the firmware (legacy), but always send the full form.
- Response notify: `[u8 opcode][u8 request id][i8 result][payload]`. Result `0` = done, `1` = list entry (more follow), negative = errno. The result is an int8, so large errno values clamp to -128.
- Known results: `-16` busy (a mode is running), `-2` file not found, `-22` invalid, `-13` stream notifications not enabled.

### Opcodes needed for v1
| Opcode | Args | Action |
|---|---|---|
| `0x01` | none | Start live stream (Audio notifications must be enabled first) |
| `0x02` | none | Stop live stream |
| `0x10` | `u8 mode` | Select mode: 0 Record, 1 Loopback, 2 Playback. Refused with `-16` while a mode is running |
| `0x11` | none | Start the selected mode (same as button 2). Refused with `-16` if already running |
| `0x12` | none | Stop the running mode |

Mode LEDs on the board: LED1 Record, LED2 Loopback, LED3 Playback; LED4 = phone connected. Playback plays the board's currently selected file (default `playback.wav` or the one set in `config.json`) until a file browser exists.

Select a mode only when none is running; show Stop while one is. A failed run is visible in Status `last_result`.

### Status (read + notify), protocol version 2
| Offset | Type | Field |
|---|---|---|
| 0 | u8 | version (2) |
| 1 | u8 | flags: bit0 streaming, bit1 recording, bit2 loopback, bit3 mode running, bit4 phone audio |
| 2 | u8 | selected mode (0 record, 1 loopback, 2 playback) |
| 3 | u8 | stream channels |
| 4 | u16 | stream rate (4000) |
| 6 | u16 | capture rate |
| 8 | u32 | sent packets |
| 12 | u32 | dropped packets |
| 16 | u32 | mode elapsed ms |
| 20 | i8 | last result (0 ok, negative errno) |
| 21 | u16 | playback progress, 0-1000 |
| 23 | u8 | playback file name length |
| 24 | bytes | playback file name (UTF-8) |

Accept a Status shorter than 24 bytes (older firmware sends 16): parse the fixed part, treat the rest as defaults. Reject anything under 16.

### Audio notification (live stream)
`[u32 first_frame][int16 L, int16 R] x N`, 4 kHz stereo. Derive N from the packet length: `N = (length - 4) / 4`. Do not assume 60.
- Left channel = MK1 = ambient / environment mic. Right channel = MK2 = body / gut mic.
- The stream is low-pass filtered at 1.8 kHz, so the signal covers 0-1.8 kHz.
- A jump in `first_frame` means packets were dropped. Verify the exact continuity rule (expected next value = previous `first_frame` + previous frame count) against the Android `audio_buffer.dart`, and fill gaps with zeros or mark them in the plot.
- The stream is independent of the modes: it works while recording, in loopback, or on its own. The SD card always keeps the full-quality recording; the live view is for watching only.
- Disabling Audio notifications makes the firmware stop the stream.

### Packet size and MTU
- The firmware sizes live-stream packets from the negotiated MTU: `frames = (MTU - 3 - 4) / 4`, capped at 60. At ATT MTU 185 (long-standing iOS value) that is 44 frames; at 247, 60.
- The firmware asks for 247. iOS may grant less. Do not require 247 anywhere.
- Phone-to-actuator packets (later) are a fixed 174 frames after the firmware patch: 8 header bytes + 174 = 182-byte write. The board refuses `0x30` if the link cannot carry that. Use the frames-per-packet value in the `0x30` reply rather than hard-coding it.
- Verify on a real iPad / iPhone / Vision Pro what `maximumWriteValueLength(for: .withoutResponse)` returns and record it in the notes below. Sources disagree on the iOS 18 value (185 vs about 244 vs 247).

## Live plot
- Two plots, stacked: ambient (environment) mic on top, body (gut) mic below. Both share the same time axis and the same vertical scale, as in the Android app (5 s window, fixed zoom steps x1 to x64).
- 5 s at 4 kHz = 20,000 samples per channel. Draw with SwiftUI `Canvas` and decimate to a min/max pair per pixel column; do the decimation off the main thread. Do not use Swift Charts: an Apple developer forum thread reports it getting laggy around 20K points. This is a reason to avoid it, not a benchmark; measure if in doubt.
- Mark dropped-packet gaps visibly.
- Keep the buffer and the drawing separate so the same buffer can feed other views later.

## Multiple devices
- One `CBCentralManager` for the app. One transport per connected peripheral. UI lists devices and lets the user pick which one's live view to show.
- A forum post reports a possible two-connection limit on visionOS 2.1. Unverified; test when visionOS work starts. One board per app instance is the v1 assumption.

## Things to verify (record results here)
- [ ] MTU granted on iPhone / iPad / Vision Pro, and live-stream packet length actually received.
- [ ] Scan finds boards by service UUID, or only by name.
- [x] `first_frame` continuity rule matches the Android app (and the firmware: `PDM.c` resets it to 0 on stream start and advances it by frames per packet). Implemented in `LiveSignalBuffer`, covered by tests.
- [ ] Notification throughput at the granted MTU, and no growing dropped-packet count in Status while streaming.
- [ ] Behaviour when the board is power-cycled or goes out of range mid-stream (reconnect and re-subscribe).

## Implementation notes
- Project is generated from `project.yml` with XcodeGen (`xcodegen generate`); the `.xcodeproj` is committed too. Deployment target iOS 17.0 (for `@Observable`); set the signing team in Xcode before running on a device.
- Spec conflict resolved: `OGDeviceManager` must own the `CBCentralManager`, but only `OGBLETransport.swift` may import CoreBluetooth. `OGBLETransport.swift` therefore holds `OGCentral` (the one `CBCentralManager`, scan/connect) next to `OGPeripheralTransport`; `OGDeviceManager` owns an `OGCentral` and stays plain Swift. `OGDevice.swift` (per-board state and commands) was added.
- Scan: filtered by service UUID; after 4 s with no result it rescans unfiltered and accepts `OpenGUT-*` names. Each device records which way it was found (shown in the list), to settle the "verify" item below.
- No auto-reconnect: after a drop the board stays listed and tapping it reconnects and re-subscribes. Test on hardware.
- The live view shows the link diagnostics (max write length, received audio packet size) for the MTU item below.
- Unit tests: `OpenGutLiveTests` (protocol fixtures, buffer gap/restart/wrap). BLE itself is untested: no hardware yet.

## Do not
- Add third-party packages without asking.
- Import CoreBluetooth outside `OGBLETransport.swift`.
- Assume 60 frames per audio packet, MTU 247, or the Android app's behaviour without checking the firmware.
- Treat the README and the Android code as ground truth when they disagree with `ble.c`; report the difference.
