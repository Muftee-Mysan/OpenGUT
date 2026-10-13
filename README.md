# OpenGut: An Open-Source Platform for Gut–Computer Interaction Research

OpenGut is an open-source platform designed to enable research at the intersection of human-computer interaction (HCI), physiology, and interoception. It provides a complete end-to-end system for sensing, analyzing, and interacting with gut activity through a wearable device, a mobile app, desktop software, and extensible documentation.

## 🚀 Motivation
The gut plays a critical role in human physiology and cognition through the gut–brain axis. Despite growing interest in gut-based interaction, existing tools are fragmented, application-specific, and lack accessibility. OpenGut addresses this gap by providing a unified, reproducible, and extensible platform for researchers and developers.

## 🧩 System Overview

| Part | Folder | What it is |
|---|---|---|
| **Wearable hardware** | [`Hardware/`](Hardware) | OpenGUT_BT840F PCB (nRF52840, Bluetooth LE), dual PDM microphones (body + ambient), microSD, DAC for a haptic actuator, 3D-printed enclosure |
| **Firmware** | [`Firmware/`](Firmware) | Recording, playback and real-time loopback; Bluetooth control and live streaming |
| **OpenGUT Live** (Android) | [`App/`](App) | Live microphone view, mode control, SD playback, and streaming audio from the phone to the actuator |
| **Desktop software** | [`Software/`](Software) | Device configuration (`config.json`), waveform/spectrogram viewer, filtering (high-pass, AudioSep) and annotation |

## ⚙️ Supported Modes
- **Logger (Record) Mode**: Long-term gut sound recording to the SD card
- **Playback Mode**: Audio/haptic rendering of gut signals from the SD card or streamed from the phone
- **Real-time Loopback Mode**: Live sensing and feedback

---

## ⚡ Quick start

1. **Download** from the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest):
   - `OpenGUT-Live-vX.Y.Z.apk`: the Android app
   - `OpenGUT-Firmware-vX.Y.Z.hex`: firmware ready to flash
2. **Flash the PCB** with an nRF52840 DK: [Firmware → Flash a ready-made firmware](Firmware/README.md#1-flash-a-ready-made-firmware-no-build-tools-needed).
3. **Prepare a microSD card** (FAT32). Optionally put WAV stimuli in the root, and a `config.json` exported from the [desktop software](Software).
4. **Install OpenGUT Live** on an Android phone: [App → Install the app](App/README.md#install-the-app-no-tools-needed).
5. Switch the PCB on, open the app, tap **Find OpenGUT board**, and start recording or playback.

The PCB also works without a phone: **Button 1** selects the mode (LED1 Record, LED2 Loopback, LED3 Playback) and **Button 2** starts and stops it.

## 🛠️ Building from source
| | Tools | Guide |
|---|---|---|
| Firmware | nRF Connect SDK v3.2.1, nRF52840 DK as programmer | [`Firmware/README.md`](Firmware/README.md#2-build-from-source) |
| App | Flutter 3.47, Android Studio (SDK 37, NDK 28.2) | [`App/README.md`](App/README.md#build-from-source) |
| Desktop software | Python 3.12 | [`Software/README.md`](Software/README.md) |
| PCB | Altium Designer | [`Hardware/README.md`](Hardware/README.md) |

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
