# Changelog and timeline

Software releases are listed first; the full project timeline (boards, enclosures, firmware) follows.

## Releases

### v2.1.0, Dec 2026: study page, browser version, ML research code
**v3 board only.** Firmware 2.1.0 has no changes from 2.0.0; it is renumbered so that the app's Firmware page, which offers the update file of the latest release, finds a matching one. A board on 2.0.0 does not need it.

**OpenGUT Live 2.1.0** (Android)
- **Study page (optional)** (#10, Lithira Budvin's App-Study screens):
  - Sign in, then start a study or join one with its 6-letter code.
  - Each recording is logged with its context: position, meal, how you feel, notes, and comments made during it.
  - The log also keeps the recording's SD file name and, after **Analyse**, the board's bowel-sound counts.
  - Researchers (owner and admins) see every participant's sessions and can export CSV.
  - Data is kept in the `open-gut` Firebase project. Audio stays on the board and the phone.
  - The rest of the app works without signing in.
- **Firestore rules** for the study (`App/firebase/firestore.rules`, 58 emulator checks, published):
  - Participants see only their own data.
  - Only the owner can make someone an admin; nobody can take over a study.
  - A session keeps the participant ID it was logged with.
- **Browser version** (#16):
  - The same app runs in Chrome or Edge on a computer or Android phone, using Web Bluetooth: live view, IMU, Files and Analyse, phone playback (Web Audio), the Study page, and firmware updates from a chosen file.
  - Published at **https://open-gut.web.app**, replacing App-Study's old web build, whose Bluetooth no longer matched the firmware.
  - Not available on Safari or iPhones/iPads, which have no Web Bluetooth.

**ML** (#11, #14, Nadha Irshad)
- New `ML/` folder:
  - the signal-based bowel-sound classifier (`classify_bs.py`; the board's analysis is its C port);
  - re-implementations of FISC-Net, BS-SED-UNet, EffUNet, and Celik et al. (adapted from Y. Celik's published code, credited);
  - an int8 model and C features for the nRF52840;
  - a synthetic bowel-sound generator;
  - two local annotation pages with the first labels.

**Repository**
- `.github/CODEOWNERS` asks the right people to review each folder, and a pull-request template (#4).

**Release files:** `OpenGUT-Firmware-v2.1.0-board-v3.hex`, `OpenGUT-Firmware-v2.1.0-board-v3-update.bin`, `OpenGUT-Live-v2.1.0.apk`.

### v2.0.0, Dec 2026: updates over Bluetooth, downloads, bowel-sound analysis
One firmware and one app: our v1.2.0 plus Lithira Budvin's firmware updates, SD downloads and on-board classifier (a C port of Nadha Irshad's `classify_bs.py`), and Ryo Hajika's iPhone fix and iOS app. **v3 board only.**

> **Upgrading from v1.x needs one wired flash.** v2.0.0 adds the MCUboot bootloader, so flash `OpenGUT-Firmware-v2.0.0-board-v3.hex` once with the DK, using **sector erase**, not *Erase all*. The IMU calibration is kept because it stays at the same address (`0xFE000`). After that, updates come over Bluetooth.

**Firmware 2.0.0**
- **Firmware updates over Bluetooth** (#5):
  - MCUboot (swap using move) checks every image against the OpenGUT signing key.
  - A new image boots as a test. It confirms itself once Bluetooth is up. If it never does, the board goes back to the previous firmware at the next reset.
  - Uploads and resets are refused while recording or streaming. Modes are blocked during an upload, and Status bit 7 shows *updating*.
  - Device Information service: the firmware version and model `opengut-v3`.
- **Download files from the SD card over Bluetooth** (#7):
  - Recordings and their `_imu.csv`, at 63–70 kB/s.
  - Downloads resume from an offset after a disconnect, and can be cancelled.
  - A recording always takes priority: starting one stops a download.
  - New opcodes `0x22` read, `0x23` cancel, `0x24` size.
- **Bowel-sound analysis of a recording on the board** (#9):
  - Opcode `0x25`. It finds bowel sounds and sorts them into the Du et al. (2018) types: SB, MB, CRS, HS, CS, UNC.
  - Sounds caused by ambient noise, clicks or movement are marked as rejected.
  - Signal features only, no ML model. It is a C port (Lithira Budvin) of Nadha Irshad's `classify_bs.py`.
  - Speed: a 3 min recording takes about 2 min. Recordings are analysed after recording, not live.
  - The types are not yet validated on real abdominal recordings. On a desk test, 56% matched the Python script's type.
- **Loopback, SD playback and phone playback share one DAC buffer.** RAM use drops from 97% to 90%.
- **Phone playback works with iPhones and iPads** (#12):
  - Phone → actuator packets are now a fixed 174 frames, so they fit the 185-byte Bluetooth packets that Apple devices use.
  - A smaller link is refused with `-122` instead of playing with gaps.
- The Bluetooth protocol stays version 3; older apps keep working. New opcodes answer `-134` on older firmware, so the app can tell.

**OpenGUT Live 2.0.0** (Android)
- **Firmware page:**
  - Shows the board's version and the latest GitHub release.
  - Installs `…-board-v3-update.bin` from the release, after checking its size, SHA-256 and version. *Choose file* installs a test build from the phone.
  - Reconnects by itself after the update and reports a rollback if the new firmware did not start.
- **Files tab:**
  - Lists the board's recordings; ✓ marks those already on the phone.
  - *Download new* saves each recording with its IMU file to `Download/OpenGUT`. Downloads resume and can be cancelled.
- **Analyse** on each recording:
  - The board analyses the file without downloading it.
  - The app shows bowel sounds per minute, the count per type next to the share in Du et al., and the event list.
  - *Save CSV* writes `<recording>_bs_events.csv`.

**iOS** (#12)
- `App/iOS_native_app`: a native iPhone/iPad app (Ryo Hajika), with scan and connect, the three modes and live waveforms. Not yet tested on a device. Phone playback at the iPhone packet size was tested from Android.

**PC tools**
- `Software/ota/ota_update.py`: update a board over Bluetooth (`list`, `info`, `upload`).
- `Software/board_files/board_files.py`:
  - `list`, `get` and `getall` download recordings; downloads resume.
  - `analyze` runs the board's analysis from the PC.
- `Firmware/tools/bs_pc`: the board's classifier built for the PC, with `compare.py` to check it against the Python script.

**Release files:** `OpenGUT-Firmware-v2.0.0-board-v3.hex` (wired flash, includes MCUboot), `OpenGUT-Firmware-v2.0.0-board-v3-update.bin` (update over Bluetooth), `OpenGUT-Live-v2.0.0.apk`.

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
| Dec 2026 | Firmware, App | **Release v2.0.0**: firmware updates over Bluetooth (MCUboot), SD downloads, bowel-sound analysis on the board; Lithira's OTA work and Ryo's iPhone fix and iOS app |
| Dec 2026 | App, ML | **Release v2.1.0**: optional Study page (Firebase), browser version of the app (Web Bluetooth), `ML/` research code |
