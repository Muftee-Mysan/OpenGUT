# Changelog and timeline

Software releases are listed first; the full project timeline (boards, enclosures, firmware) follows.

## Releases

### v1.2.0, Dec 2026: IMU
- **Firmware 1.2.0, v3 board only.** v1 and v2 are no longer supported: their last firmware is [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0) (source in the `v1.1.0` tag).
- **BHI360 IMU recorded with every WAV:** `REC/recNNNN_imu.csv` with accelerometer, gyroscope, gravity, linear acceleration and motion events (100 Hz, ±4 g, ±250 °/s by default), plus clock rows that put the IMU on the audio's time axis. The IMU runs only while recording or when the app asks. New `config.json` keys: `imu`, `imu_rate`, `imu_accel_range`, `imu_gyro_range`.
- **IMU calibration stored on the board** (axis remap with z out of the skin, accelerometer offsets, gyroscope re-trim), applied at every power-up; survives firmware updates but not a chip erase.
- **Bluetooth protocol 3:** Status flags for *IMU present* and *IMU logging*; new IMU service for the live view and calibration.
- **OpenGUT Live 1.1.0:** new IMU tab (live acceleration and rotation, fixed scales, zoom, Zero, gravity removed; IMU state, calibration and recording row count); the Record card shows whether the IMU is logging. Works with older firmware too (no IMU tab).
- **PC tools** in [`Software/imu_viewer`](Software/imu_viewer): IMU viewer with calibration and bench checks (self-test, still, six-position, rotation, soak), `imu_convert.py` (IMU file to g, °/s and seconds on the audio clock) and `imu_sync_check.py` (tap test for IMU/audio alignment).
- Bench results on a v3 board: noise 0.8–1.3 mg, gyro bias ≤ 0.011 °/s, six-position offsets ≤ 2 mg and scale ≤ 0.13 %, 90° turn measured as 91.5°, 30 min stream with nothing lost.

### Firmware v1.1.0, 11 Dec 2026
- **One firmware for every nRF52840 board.** Each release now has a file per board: `OpenGUT-Firmware-v1.1.0-board-v1.hex`, `-board-v2.hex`, `-board-v3.hex`.
- Added `Firmware/boards/opengut_v2.overlay` (tested on a v2 board) and `opengut_v1.overlay` (not yet tested on hardware).
- No change in behaviour on v3.
- OpenGUT Live app: unchanged, still v1.0.0.

### v1.0.0, 13 Oct 2026
- **Firmware 1.0.0** for the v3 board: the Button-based and UI-based firmware merged into one; Bluetooth LE control, a live 4 kHz microphone stream, phone-to-actuator audio streaming, recording file names with date and time.
- **OpenGUT Live 1.0.0**: the first Android app (live microphone view, mode control, SD playback, streaming audio to the actuator).

## Project timeline

| Date | Area | What happened |
|---|---|---|
| Feb 2026 | Hardware | **v1** board designed in Altium (Gerbers 27 Feb 2026) |
| Feb – Apr 2026 | Enclosure | **v1-v2** enclosure: top and bottom covers (Feb), skin-contact cone (Mar), STL files (Apr) |
| Mar 2026 | Firmware | First prototype on the nRF52840 DK: WAV playback from SD ([`archive/2026-03_dk-prototype`](Firmware/archive/2026-03_dk-prototype)) |
| 7 Apr 2026 | Software | First desktop software: configuration, waveform and spectrogram viewer |
| 10 Apr 2026 | Firmware | "Firmware 1" for v1: Button-based and UI-based variants ([`archive/2026-04_*`](Firmware/archive)) |
| May 2026 | Firmware | Hardware bring-up tests for v1 and v2 ([`archive/2026-05_bring-up-tests`](Firmware/archive/2026-05_bring-up-tests)); button firmware ported to v2 |
| May – Jun 2026 | Hardware | **v2** board in KiCad (also called v1.5): adds the BHI360 IMU and a 3.5 mm jack; added to the project 5 Jun 2026 |
| Jun 2026 | Hardware | **v3** board (OpenGUT_BT840F) in Altium; JLCPCB order files 5 Jun 2026 |
| 16 Jun 2026 | Software | Desktop software update; AudioSep moved to its own repository (submodule) |
| 13 Oct 2026 | Firmware, App | **Release v1.0.0**: single firmware for v3 and the OpenGUT Live app |
| 13 Oct 2026 | Enclosure | **v3** enclosure (two-part case) by Robin |
| Oct – Dec 2026 | Hardware | **v4 / FYPv1** board in KiCad: nRF5340, nPM1300, four microphones; final revision 2 Dec 2026, ordered from JLCPCB |
| 11 Dec 2026 | Firmware | **Release v1.1.0**: the same firmware for v1, v2 and v3 |
| Dec 2026 | Firmware, App, Software | **Release v1.2.0**: BHI360 IMU recording, calibration and live view; v3 only (v1/v2 stay on v1.1.0) |
