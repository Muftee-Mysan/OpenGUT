# OpenGUT Live (Android app)

Connects to an OpenGUT PCB over Bluetooth LE to:

- **Watch the microphones live:** ambient mic (MK1) and body mic (MK2) as two scrolling waveforms (last 5 s, 4 kHz view, fixed zoom ×1–×64)
- **Control the board:** select and start/stop **Record**, **Loopback** and **Playback**, exactly like the PCB buttons (both stay in sync)
- **Play SD files to the actuator:** browse the `.wav` files on the board's SD card (stimuli in the root, recordings in `REC/`) and play one
- **Stream audio from the phone to the actuator:** pick an MP3, AAC/M4A, WAV, FLAC or OGG file on the phone; it is decoded, resampled to 8 kHz stereo and streamed to the DAC
- **Name recordings with the date and time:** the app gives the board the phone's clock on every connect

Android 8.0 or newer with Bluetooth LE. Tested on a Samsung Galaxy S24+ (Android 16).

---

## Install the app (no tools needed)

1. On the phone, open the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest) and download **`OpenGUT-Live-vX.Y.Z.apk`**.
2. Open the downloaded file. Android asks to allow installs from your browser or file manager: tap **Settings → Allow from this source**, then go back and tap **Install**.
3. If Play Protect warns about an unknown app, choose **Install anyway**. The APK is signed by the OpenGUT project, not distributed through the Play Store.
4. Open **OpenGUT Live** and allow **Nearby devices** when asked. That is the Bluetooth permission; the app does not use your location.

**Updating:** install a newer APK over the old one. If Android says the package conflicts with an existing one, uninstall the old OpenGUT Live first. This only happens if your old copy was built and signed on another computer.

## Use it

1. Switch the PCB on. Close **nRF Connect** or any other app connected to the board: the board accepts one phone at a time.
2. Tap **Find OpenGUT board**, then the `OpenGUT-XXXX` entry. LED4 on the PCB lights up.
3. **Live** tab: choose a mode and press **Start**; press **Start live view** to see the microphones. Use 🔍− / 🔍+ to zoom; both channels always share the same scale.
4. **Playback** tab:
   - **Play from phone:** *Choose file* → *Play*. LED3 blinks while the actuator plays; *Stop* or Button 2 stops it.
   - **SD card:** tap a file to select it, or ▶ to play it straight away.

The live view is for watching only; full-quality audio is always recorded on the SD card.

---

## Build from source

### Requirements
- [Flutter](https://docs.flutter.dev/get-started/install) **3.47** (stable)
- [Android Studio](https://developer.android.com/studio) for the Android SDK, with **SDK Platform 37** and **NDK 28.2.13676358** (*SDK Manager → SDK Platforms / SDK Tools*)
- `flutter doctor` should show the Android toolchain as ready

### Run on a phone
1. On the phone: *Settings → About phone → Software information*, tap **Build number** 7 times, then *Developer options → USB debugging* on.
2. Connect it by USB and accept the "Allow USB debugging?" prompt.
3. From this folder:
   ```bash
   flutter pub get
   flutter run --release
   ```

### Tests
```bash
flutter analyze
flutter test
```
The tests cover the Bluetooth packet formats, the live-view buffer's gap detection, and the ADPCM encoder used for phone audio.

### Build a release APK
```bash
flutter build apk --release
# -> build/app/outputs/flutter-apk/app-release.apk
```

Release APKs are signed with the key named in `android/key.properties`:

```properties
storePassword=...
keyPassword=...
keyAlias=opengut
storeFile=C:/path/to/opengut-release.jks
```

That file and the keystore are **never committed** (see `android/.gitignore`). Without them the build falls back to the debug key, which is fine for your own testing. Published releases should always be signed with the same project key, so that updates install over earlier versions.

### Code layout
| File | What it does |
|---|---|
| `lib/opengut_ble.dart` | Bluetooth protocol: UUIDs, commands/responses, status, audio packets (matches `Firmware/README.md`) |
| `lib/main.dart` | Scanning, connecting, tabs |
| `lib/live_tab.dart` | Mode controls and live waveforms |
| `lib/playback_tab.dart` | SD file browser and phone-to-actuator streaming |
| `lib/audio_buffer.dart`, `lib/waveform_painter.dart` | Rolling 5 s buffer and waveform drawing |
| `lib/phone_stream.dart`, `lib/adpcm.dart` | Phone audio: decode, IMA ADPCM, credit-based sending |
| `android/.../AudioDecoder.kt` | Native MP3/AAC/WAV/FLAC/OGG decoding (MediaCodec) and resampling to 8 kHz |

### Third-party licences
Bluetooth uses [`flutter_blue_plus`](https://pub.dev/packages/flutter_blue_plus), which is free for personal, nonprofit and educational use (the app declares `License.nonprofit`). **Commercial use of OpenGUT Live needs a commercial `flutter_blue_plus` licence.** The library may send a small anonymous licence ping (package name, version, date) at build time. Other packages: `permission_handler` (MIT), `file_picker` (MIT).
