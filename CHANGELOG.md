# Changelog and timeline

Software releases are listed first; the full project timeline (boards, enclosures, firmware) follows.

## Releases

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
