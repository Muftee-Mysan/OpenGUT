# OpenGUT Live (Android app and browser)

Connects to an OpenGUT PCB over Bluetooth LE to:

- **Watch the microphones live:** ambient mic (MK1) and body mic (MK2) as two scrolling waveforms (last 5 s, 4 kHz view, fixed zoom ×1–×64)
- **Control the board:** select and start/stop **Record**, **Loopback** and **Playback**, exactly like the PCB buttons (both stay in sync)
- **Play SD files to the actuator:** browse the `.wav` files on the board's SD card (stimuli in the root, recordings in `REC/`) and play one
- **Stream audio from the phone to the actuator:** pick an MP3, AAC/M4A, WAV, FLAC or OGG file on the phone; it is decoded, resampled to 8 kHz stereo and streamed to the DAC
- **Name recordings with the date and time:** the app gives the board the phone's clock on every connect
- **Watch the IMU** (v3 board, firmware 1.2.0+): acceleration and rotation rate live, the IMU's state and calibration, and whether the current recording is logging the IMU
- **Download recordings** (firmware 2.0.0+): copy recordings and their `_imu.csv` from the board's SD card to the phone, without taking the card out
- **Analyse recordings** (firmware 2.0.0+): the board finds the bowel sounds in a recording on its card and sorts them into the six types of Du et al. (2018); the app shows the counts and events and saves them as CSV
- **Take part in a study** (optional, needs internet to sign in): each recording is logged with the participant's position, meal and feelings, comments made during it, and its bowel-sound analysis; researchers see everyone's logs
- **Update the board's firmware** (firmware 2.0.0+): install the latest release from GitHub, or a signed file on the phone, over Bluetooth

Android 8.0 or newer with Bluetooth LE. Tested on a Samsung Galaxy S24+ (Android 16).

**In a browser:** the same app runs at **https://open-gut.web.app** in Chrome or Edge on a computer (Windows, macOS, Linux, ChromeOS) or an Android phone, using Web Bluetooth. Safari and iPhones/iPads have no Web Bluetooth. Differences from the Android app:
- downloads and CSVs go to the browser's Downloads folder, and an interrupted download starts again (keep the tab open until it finishes);
- firmware updates install a file you choose: download the `…-update.bin` from the release page first (a browser cannot fetch GitHub's release files itself);
- after a firmware update the page reconnects to the board you picked; if that fails, press **Find OpenGUT board** and pick it again.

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
5. **IMU** tab (only shown when the board's firmware has the IMU):
   - The card at the top shows the IMU's state, rates and ranges, calibration and accuracy. While recording it shows how many IMU rows went into the `_imu.csv` and how many were dropped (should stay 0). If the IMU failed at power-up it says at which step.
   - **Start IMU view** plots the last 10 s of acceleration (g) and rotation rate (°/s), x red, y green, z blue, on fixed scales (🔍− / 🔍+ per plot). It uses the board's `config.json` settings and also works during a recording.
   - The 🌐 button switches acceleration to *gravity removed*. **Zero** subtracts the last second's average, so small movements fit a small scale; **Unzero** undoes it. Both only change the plot.
   - While recording, the Live tab's mode card shows *IMU: logging to _imu.csv* (or a red warning if the IMU is not logging).

6. **Files** tab (firmware 2.0.0+): the recordings on the card, ✓ for those already on the phone.
   - **Download new** copies every recording that is not on the phone yet, each with its `_imu.csv`; ⬇ on a row copies one. They go to **`Download/OpenGUT`** on the phone, where file managers, Drive or a PC over USB can see them.
   - About 60 kB/s: a recording takes roughly as long to download as it took to record. The live view stops during a download (it shares the radio).
   - The board must be idle. Starting a recording (Button 2 or the app) stops the download; tap **Download new** later and it resumes where it stopped.
   - **Analyse** on a row has the board analyse that recording on its card (nothing is downloaded; takes about 60% of the recording's length). The page fills in as it goes: bowel sounds per minute, count per type next to the share in the paper, and every event (time, length, pulses, pitch); **Show left out** adds the sounds it rejected (outside sound, clicks, too long). **Save CSV** writes `<recording>_bs_events.csv` to `Download/OpenGUT`. The types come from signal features, not machine learning, and are not yet validated: treat them as a guide.
7. **Firmware** (⤓ button in the top bar):
   - Shows the board's firmware version and the latest release on GitHub. **Install** downloads it, checks it, and sends it to the board (about a minute). The board then restarts and swaps the firmware (about 30 s, LEDs off: keep it powered), and the app reconnects and checks that the new version runs.
   - **Choose file** installs a signed `…-update.bin` or `zephyr.signed.bin` from the phone, for example a test build.
   - If the new firmware does not start, the board goes back to the previous one by itself and the app says so. Recordings, settings and the IMU calibration are kept.
   - A board with firmware older than 2.0.0 has no bootloader for this: flash 2.0.0 once with the DK ([Firmware README](../Firmware/README.md)).
8. **Study** (🧪 button in the top bar; optional). This part is Lithira Budvin's study app (App-Study).
   - **Create an account** with your name, email and password, then enter the **study code** your researcher gave you and agree to take part. You are shown under a participant ID, such as P-1A2B3; the researcher can change it to, for example, P001.
   - The **Live** tab then shows **This recording**: set your position, meal and how you feel. When a recording starts (in the app or with Button 2 while connected), the app asks you to check these. A session is logged with the start time, the board's name and your answers.
   - While recording, **Change** logs a timed update (for example "Position: Sitting → Lying down"). **Add a comment** logs a timed note (for example "cramps"). Changes in the first 2 minutes correct the starting details instead.
   - When the recording stops, the end time and the recording's file on the card are added. **Analyse** on the Files tab then adds the bowel-sound counts to that session.
   - The **Study** page lists your recordings by day. **Leave this study** stops logging; your logs stay with the researchers.
   - **Researchers:** *I am a researcher: start a new study* creates a study and its code. You become its owner and see the supervisor dashboard:
     - every session, filterable by participant and exportable as CSV to `Download/OpenGUT`
     - participants: rename IDs, make admins, remove
     - the options the form offers
   - Logging works offline: answers are saved on the phone and uploaded when there is internet. Recordings made while the phone is not connected to the board are not logged.
   - Where the data is kept and who can see it: [firebase/README.md](firebase/README.md).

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
The tests cover the Bluetooth packet formats (including the IMU data and status), the live-view buffers' gap detection, and the ADPCM encoder used for phone audio.

### Build a release APK
```bash
flutter build apk --release
# -> build/app/outputs/flutter-apk/app-release.apk
# phones only need arm64; this is a third of the size and downloads one engine file:
flutter build apk --release --target-platform android-arm64
```

If the build stops for a long time at `configureCMakeRelease`, check that *SDK Manager → SDK Tools → CMake 3.22.1* is really installed (a half-installed, empty `Sdk/cmake/3.22.1` folder makes Gradle try to download it again). After a Flutter upgrade the first build downloads the new Flutter engine (about 40 MB per CPU type), which is slow on a slow network.

Release APKs are signed with the key named in `android/key.properties`:

```properties
storePassword=...
keyPassword=...
keyAlias=opengut
storeFile=C:/path/to/opengut-release.jks
```

That file and the keystore are **never committed** (see `android/.gitignore`). Without them the build falls back to the debug key, which is fine for your own testing. Published releases should always be signed with the same project key, so that updates install over earlier versions.

### Browser version
```bash
flutter run -d chrome          # try it locally (Web Bluetooth works on localhost)
flutter build web --release    # -> build/web
```
Publishing to https://open-gut.web.app (Firebase Hosting, needs access to the `open-gut` project): see [`firebase/README.md`](firebase/README.md#publish-the-browser-version).

### Code layout
| File | What it does |
|---|---|
| `lib/opengut_ble.dart` | Bluetooth protocol: UUIDs, commands/responses, status, audio packets (matches `Firmware/README.md`) |
| `lib/main.dart` | Scanning, connecting, tabs |
| `lib/live_tab.dart` | Mode controls and live waveforms |
| `lib/playback_tab.dart` | SD file browser and phone-to-actuator streaming |
| `lib/audio_buffer.dart`, `lib/waveform_painter.dart` | Rolling 5 s buffer and waveform drawing |
| `lib/phone_stream.dart`, `lib/adpcm.dart` | Phone audio: decode, IMA ADPCM, credit-based sending |
| `lib/imu.dart` | IMU service: UUIDs, data packets, status, rolling buffers on the BHI360 clock |
| `lib/imu_tab.dart` | IMU tab: status card and live plots |
| `lib/files_tab.dart` | Files tab: SD downloads with resume |
| `lib/analysis_page.dart`, `lib/bs_analysis.dart` | Bowel-sound analysis of a recording on the board, its events and CSV |
| `lib/study/` | Study page (Lithira Budvin's App-Study): sign-in, join or start a study, the recording form, session log, supervisor dashboard |
| `lib/firebase_options.dart`, `firebase/` | The study's Firebase project, its Firestore rules and their tests |
| `lib/smp.dart` | mcumgr SMP client and CBOR (from Lithira Budvin's App-Study) |
| `lib/firmware.dart`, `lib/firmware_page.dart` | Firmware versions, GitHub release check, the update flow and its screen |
| `lib/platform/` | What differs between Android and the browser: where files are saved, how downloads are kept, how phone audio is decoded (MediaCodec or Web Audio) |
| `web/` | The browser page (`flutter build web`), published to open-gut.web.app |
| `android/.../AudioDecoder.kt` | Native MP3/AAC/WAV/FLAC/OGG decoding (MediaCodec) and resampling to 8 kHz |

### Third-party licences
Bluetooth uses [`flutter_blue_plus`](https://pub.dev/packages/flutter_blue_plus), which is free for personal, nonprofit and educational use (the app declares `License.nonprofit`). **Commercial use of OpenGUT Live needs a commercial `flutter_blue_plus` licence.** The library may send a small anonymous licence ping (package name, version, date) at build time. Other packages: `permission_handler` (MIT), `file_picker` (MIT), `crypto` (BSD-3). The firmware page asks `api.github.com` for the latest release (no account, nothing about the user or the board is sent).
