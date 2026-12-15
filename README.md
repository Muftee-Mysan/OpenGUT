# OpenGut: An Open-Source Platform for Gut–Computer Interaction Research

OpenGut is an open-source platform designed to enable research at the intersection of human-computer interaction (HCI), physiology, and interoception. It provides a complete end-to-end system for sensing, analyzing, and interacting with gut activity through a wearable device, a mobile app, desktop software, and extensible documentation.

<p align="center">
  <img src="Enclosure/v3/Images/OpenGUT-v3_enclosure_closed.jpg" width="30%"/>
  <img src="Hardware/v3/Images/OpenGUT-v3_pcb_in_case_2.jpg" width="30%"/>
  <img src="Enclosure/v3/Images/OpenGUT-v3_enclosure_bottom_diaphragm.jpg" width="30%"/>
  <br/>
  <em>The current OpenGUT device (v3): closed case, board inside, skin-contact diaphragm.</em>
</p>

## 🚀 Motivation
The gut plays a critical role in human physiology and cognition through the gut–brain axis. Despite growing interest in gut-based interaction, existing tools are fragmented, application-specific, and lack accessibility. OpenGut addresses this gap by providing a unified, reproducible, and extensible platform for researchers and developers.

## 🧩 What is in this repository

| Folder | What it is |
|---|---|
| [`Hardware/`](Hardware) | Every PCB revision (v1, v2, v3, v4 / FYPv1): Altium and KiCad sources, JLCPCB order files (Gerbers, BOM, CPL), schematics, 3D models, photos |
| [`Enclosure/`](Enclosure) | 3D-printable enclosures per board: CAD sources, STL files, assembly guide |
| [`Firmware/`](Firmware) | Firmware for the v3 board: record (audio + IMU), playback, real-time loopback, Bluetooth LE; plus the [firmware history](Firmware/archive) |
| [`App/`](App) | **OpenGUT Live** app for Android and the browser ([open-gut.web.app](https://open-gut.web.app)): live microphone and IMU view, mode control, SD playback, streaming audio from the phone to the actuator, study page |
| [`Software/`](Software) | Desktop software: device configuration (`config.json`), waveform/spectrogram viewer, filtering (high-pass, AudioSep), annotation; [IMU viewer, calibration and IMU file tools](Software/imu_viewer) |
| [`CHANGELOG.md`](CHANGELOG.md) | Release notes and the project timeline |

## 🔧 Board versions

| Version | Date | Design | MCU | Highlights | Firmware |
|---|---|---|---|---|---|
| [**v1**](Hardware/v1) | Feb 2026 | Altium | nRF52840 (BT840F) | First PCB; screw-terminal actuator output | last: v1.1.0 (untested) |
| [**v2**](Hardware/v2) | May – Jun 2026 | KiCad | nRF52840 (BT840F) | Adds BHI360 IMU and 3.5 mm audio jack | last: v1.1.0 |
| [**v3**](Hardware/v3) | Jun 2026 | Altium | nRF52840 (BT840F) | **Current board**, JLCPCB-assembled; IMU recorded from 1.2.0 | `board-v3` (current) |
| [**v4 / FYPv1**](Hardware/v4-FYPv1) | Oct – Dec 2026 | KiCad | nRF5340 (BT40F) | nPM1300 PMIC with USB-C charging, 4 mics, BMI270 IMU | not yet |

Full comparison: [`Hardware/README.md`](Hardware/README.md).

## ⚙️ Supported Modes
- **Logger (Record) Mode**: Long-term gut sound recording to the SD card, with the IMU (accelerometer, gyroscope) on the same time axis for motion-noise cancellation
- **Playback Mode**: Audio/haptic rendering of gut signals from the SD card or streamed from the phone
- **Real-time Loopback Mode**: Live sensing and feedback

---

## ⚡ Quick start

1. **Download** from the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest):
   - `OpenGUT-Live-vX.Y.Z.apk`: the Android app
   - `OpenGUT-Firmware-vX.Y.Z-board-v3.hex`: the firmware for the v3 board (v1 and v2: use [release v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0); see [which file for which board](Firmware/README.md#which-file-for-which-board))
   - `OpenGUT-Firmware-vX.Y.Z-board-v3-update.bin`: the same firmware as an update over Bluetooth (from v2.0.0; the app installs it from its **Firmware** page)
2. **Flash the PCB** with an nRF52840 DK: [Firmware → Flash a ready-made firmware](Firmware/README.md#1-flash-a-ready-made-firmware-no-build-tools-needed). Needed once: from v2.0.0 later updates go over Bluetooth.
3. **Prepare a microSD card** (FAT32). Optionally put WAV stimuli in the root, and a `config.json` exported from the [desktop software](Software).
4. **Install OpenGUT Live** on an Android phone: [App → Install the app](App/README.md#install-the-app-no-tools-needed). Or, without installing, open **https://open-gut.web.app** in Chrome or Edge on a computer or Android phone.
5. Switch the PCB on, open the app, tap **Find OpenGUT board**, and start recording or playback.

The PCB also works without a phone: **Button 1** selects the mode (LED1 Record, LED2 Loopback, LED3 Playback) and **Button 2** starts and stops it.

**Building a board?** Order it from JLCPCB with the files in `Hardware/vN/Fabrication/` ([how](Hardware/README.md#ordering-a-board-from-jlcpcb)), then print its enclosure from [`Enclosure/`](Enclosure).

## 🛠️ Building from source
| | Tools | Guide |
|---|---|---|
| Firmware | nRF Connect SDK v3.2.1, nRF52840 DK as programmer | [`Firmware/README.md`](Firmware/README.md#2-build-from-source) |
| App | Flutter 3.47, Android Studio (SDK 37, NDK 28.2) | [`App/README.md`](App/README.md#build-from-source) |
| Desktop software | Python 3.12 | [`Software/README.md`](Software/README.md) |
| PCB | Altium Designer (v1, v3), KiCad 9 (v2, v4 / FYPv1) | [`Hardware/README.md`](Hardware/README.md) |
| Enclosure | SolidWorks (v1-v2) or any STEP-capable CAD (v3); any FDM printer | [`Enclosure/README.md`](Enclosure/README.md) |

Clone with the AudioSep submodule:
```bash
git clone --recursive https://github.com/Muftee-Mysan/OpenGUT.git
```

---

## 📊 Validation
OpenGut has been technically evaluated for:
- Signal quality (high correlation with medical-grade stethoscopes)
- Longitudinal gut activity tracking
- 24-hour recording capability with low power consumption

## 💡 Applications
- Interoception research and bodily awareness
- Mental and emotional state sensing
- Health monitoring and digestion studies
- Interactive media and immersive experiences
- Biofeedback and wearable computing

## 🔓 Open Source Vision
OpenGut aims to lower the barrier to entry in gut-computer interaction research by providing a fully open, reproducible, and extensible platform for the community.

The Android app uses [`flutter_blue_plus`](https://pub.dev/packages/flutter_blue_plus), which is free for personal, nonprofit and educational use; commercial use of the app needs a commercial licence for that library (see [`App/README.md`](App/README.md#third-party-licences)).

## 🤝 Contributions
We welcome contributions from researchers, engineers, and designers interested in advancing gut-based interaction systems.
