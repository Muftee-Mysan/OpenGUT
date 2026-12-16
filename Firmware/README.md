# OpenGUT Firmware

Firmware for the **v3** OpenGUT board (Fanstel BT840F, nRF52840). It records the two PDM microphones to the SD card, together with the **BHI360 IMU** (accelerometer and gyroscope, for motion-noise cancellation), plays audio to the haptic actuator through the PCM5102A DAC, loops the microphones back to the actuator live, and talks to the **OpenGUT Live** Android app over Bluetooth LE.

- Built with **nRF Connect SDK (NCS) v3.2.1** (Zephyr 4.2)
- Current version: see [`VERSION`](VERSION); changes per release in [`../CHANGELOG.md`](../CHANGELOG.md)
- Earlier firmware (March – May 2026) is kept in [`archive/`](archive)
- The v4 / FYPv1 board (nRF5340) needs its own firmware, not written yet

### Which file for which board
| Board | Firmware |
|---|---|
| [v3](../Hardware/v3) (current) | `OpenGUT-Firmware-vX.Y.Z-board-v3.hex` from the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest) |
| [v1](../Hardware/v1), [v2](../Hardware/v2) | **No longer supported.** The last firmware for them is [v1.1.0](https://github.com/Muftee-Mysan/OpenGUT/releases/tag/v1.1.0) (`…-board-v1.hex`, `…-board-v2.hex`); its source, with the v1/v2 overlays, is the [`v1.1.0` tag](https://github.com/Muftee-Mysan/OpenGUT/tree/v1.1.0/Firmware). |

Not sure which board you have? Compare it with the pictures in [`../Hardware`](../Hardware).

---

## 1. Flash a ready-made firmware (no build tools needed)

### What you need
- The OpenGUT PCB with a charged battery (or another supply on the battery connector)
- An **nRF52840 DK** (used as the programmer) and its USB cable
- The 10-pin 1.27 mm SWD cable (DK **Debug Out** → PCB **Debug In**)
- `OpenGUT-Firmware-vX.Y.Z-board-v3.hex` from the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest)

### Wiring
1. Plug the DK into your computer (the USB port next to the DK's power switch) and switch the DK **on**.
2. Connect the 10-pin cable from the DK's **Debug Out** header to the PCB's **Debug In** header.
3. **Power the PCB.** The DK only programs an external board when it sees power on it; otherwise it programs its own chip.

### Option A: nRF Connect for Desktop (graphical)
1. Install [nRF Connect for Desktop](https://www.nordicsemi.com/Products/Development-tools/nRF-Connect-for-Desktop) and open the **Programmer** app.
2. Select the DK in the device list (top left).
3. **Add file** → choose `OpenGUT-Firmware-vX.Y.Z-board-v3.hex`.
4. Click **Write** (not *Erase all*, which also deletes the IMU calibration; see below). When it finishes, the PCB restarts: all four LEDs light briefly, then LED1 stays on.

### Option B: command line
Install the [nRF Util](https://www.nordicsemi.com/Products/Development-tools/nRF-Util) `device` command (or the older nRF Command Line Tools with `nrfjprog`), then:

```bash
# nRF Util
nrfutil device program --firmware OpenGUT-Firmware-vX.Y.Z-board-v3.hex --options chip_erase_mode=ERASE_RANGES_TOUCHED_BY_FIRMWARE
nrfutil device reset

# or nrfjprog
nrfjprog --program OpenGUT-Firmware-vX.Y.Z-board-v3.hex --sectorerase --verify --reset
```

`--sectorerase` (or `ERASE_RANGES_TOUCHED_BY_FIRMWARE`) keeps the chip's UICR settings and the **IMU calibration** (stored at the top of the flash) intact. A chip erase (`--chiperase`, *Erase all*, `--recover`) deletes the calibration: redo it with the [IMU viewer](../Software/imu_viewer).

### First flash with the bootloader (once per board)
From v2.0.0 the firmware starts with the **MCUboot** bootloader, so it can be updated over Bluetooth afterwards (section 3, *Firmware updates over Bluetooth*). A board that runs v1.2.0 or older has no bootloader: flash the v2.0.0 `.hex` with the DK once, exactly as above. The `.hex` contains the bootloader and the application. Every later update can go over Bluetooth.

Flashing a `.hex` with the DK keeps working at any time, whatever is on the board (for example after a failed update).

### Check it worked
After a reset the board shows all LEDs for half a second, then **LED1** (Record mode). On a phone, the **OpenGUT Live** app (or nRF Connect for Mobile) should find a device called `OpenGUT-XXXX`.

### Troubleshooting
| Symptom | Fix |
|---|---|
| `Unable to connect to a debugger` | Close other tools using the DK (nRF Connect for VS Code, another Programmer window), unplug and re-plug the DK's USB. |
| The DK programs itself instead of the PCB | The PCB is not powered: check the battery and the PCB power switch. |
| `Access protection is enabled` | Run `nrfjprog --recover` (or *Erase all* in the Programmer). This erases the whole chip, including the IMU calibration; flash again, then recalibrate. |
| Board does nothing after flashing | Press the PCB's RESET button or power-cycle it. |

---

## 2. Build from source

1. Install **nRF Connect SDK v3.2.1** and its toolchain. The easiest way is [nRF Connect for VS Code](https://www.nordicsemi.com/Products/Development-tools/nRF-Connect-for-VS-Code): *Manage SDKs → v3.2.1*, *Manage toolchains → v3.2.1*.
2. Build this folder for the board target **`nrf52840dk/nrf52840`**. The overlay [`nrf52840dk_nrf52840.overlay`](nrf52840dk_nrf52840.overlay) is applied automatically and maps everything to the **v3** PCB.
   - **VS Code:** *Add build configuration* → board `nrf52840dk/nrf52840` → *Build*.
   - **Command line** (from an NCS toolchain shell, inside this folder):
     ```bash
     west build -b nrf52840dk/nrf52840 -d build_v3
     ```
3. Flash with the DK wired as above: `west flash -d build_v3` (or *Flash* in VS Code). The image is `build_v3/merged.hex` (bootloader + application), the same file the releases provide. `west flash` erases only the sectors it writes, so the IMU calibration is kept.

The build makes two images:

| File | What it is | Use |
|---|---|---|
| `build_v3/merged.hex` | MCUboot + signed application | Wired flash with the DK |
| `build_v3/Firmware/zephyr/zephyr.signed.bin` (also in `build_v3/dfu_application.zip`) | Signed application only | Update over Bluetooth |

### Signing key
MCUboot only boots an application signed with the key it was built with (ECDSA P-256).

- **Development builds** (the commands above) use MCUboot's public test key and print `Using default MCUboot signing key file`. Anyone can sign images for a board running such a build. Fine on your desk, not for boards given to other people.
- **Release builds** use the OpenGUT key, which is **not in this repository**. The maintainer keeps it at `~/.opengut/opengut-mcuboot-ecdsa-p256.pem`, with a backup off the PC:
  ```bash
  west build -p always -b nrf52840dk/nrf52840 -d build_release -- \
    -DSB_CONFIG_BOOT_SIGNATURE_KEY_FILE=\"C:/Users/<you>/.opengut/opengut-mcuboot-ecdsa-p256.pem\"
  ```
  Check it: `imgtool.py verify -k <key.pem> build_release/Firmware/zephyr/zephyr.signed.bin` prints `Image was correctly validated`.

A board only accepts updates signed with the same key as its bootloader. If the key is lost, the boards can only be updated with the DK. If it leaks, anyone in Bluetooth range could install firmware: make a new key and reflash every board with the DK. A board with a development bootloader moves to the release key with one wired flash of a release `.hex`.

### Flash layout
Fixed in [`pm_static.yml`](pm_static.yml) so that every future version can update every board in the field. **Do not change it** without reflashing all boards with the DK.

| Address | Size | Partition |
|---|---|---|
| `0x00000` | 48 KB | MCUboot |
| `0x0C000` | 484 KB | Slot 0: the running application (`0x0C000` image header, code from `0x0C200`) |
| `0x85000` | 484 KB | Slot 1: where an update is received |
| `0xFE000` | 8 KB | Settings: **IMU calibration** (same address as v1.2.0, so it survives the move to v2.0.0) |

The application uses about 320 KB of its 484 KB.

`CONFIG_DISABLE_FLASH_PATCH` (suggested by an NCS build warning) stays off: it would also disable hardware breakpoints for debugging.

### Board notes (why the overlay looks the way it does)
- **Regulators:** the PCB has no DC/DC inductors, so both regulators run in LDO mode (`&reg0` disabled, `&reg1` LDO). The chip runs in normal-voltage mode from the 3.0 V CPVDD LDO.
- **QSPI is disabled:** the DK's QSPI flash pins (P0.17, P0.19–P0.23) would clash with the I2S LRCLK and PDM CLOCK.
- **32 kHz clock:** the internal RC oscillator, calibrated (`CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC`).
- **IMU:** I2C0 (TWIM, 400 kHz) on P0.26/P0.27, reset and interrupt lines in `zephyr,user` (`imu-reset-gpios`, `imu-int-gpios`). The BHI360 has no flash of its own: the firmware uploads the Bosch BHI360 firmware image ([`lib/bhi360`](lib/bhi360)) to its RAM at every power-up, which takes about 2 s. A build whose devicetree has no IMU compiles the IMU code as stubs.

### Source layout
| File | What it does |
|---|---|
| `src/main.c` | Mode state machine: buttons, app commands, LEDs, auto-start from `config.json` |
| `src/PDM.c` | Audio engine: one capture thread feeding the SD recorder, the loopback and the 4 kHz live stream |
| `src/Playback.c` | WAV playback from the SD card to the DAC |
| `src/phone_stream.c` | Audio streamed from the phone (IMA ADPCM, jitter buffer, credit flow control) |
| `src/ble.c` | Bluetooth LE: advertising, GATT service, commands and responses |
| `src/remote.c` | Shared state between Bluetooth and the main loop; board clock set by the phone |
| `src/app_config.c` | Reads `config.json` from the SD card |
| `src/imu.c` | BHI360 bring-up, sensor configuration, calibration operations, data from the BHI360 FIFO |
| `src/imu_log.c` | Writes the `_imu.csv` next to each recording, with the clock-sync rows |
| `src/imu_store.c` | Stores the IMU calibration and axis remap in flash (Zephyr settings, key `imu/cal`) |
| `src/ble_imu.c` | Bluetooth IMU service: live IMU view and calibration commands |
| `src/ble_file.c` | SD card downloads and file analysis over Bluetooth (opcodes `0x22`–`0x25`) |
| `src/bs_classify.c` | Bowel-sound classifier (Lithira Budvin; port of `classify_bs.py`) |
| `src/i2s_tx_mem.c` | One RAM block for the DAC buffers, shared by loopback, SD playback and phone playback (only one runs at a time) |
| `src/ota.c` | Firmware updates: refuses an upload during a mode, confirms a new image once it works, rolls back if not |
| `src/device_info.c` | Bluetooth Device Information service (firmware version, board) |
| `pm_static.yml`, `sysbuild.conf`, `sysbuild/` | Flash layout and MCUboot configuration (MCUboot gets the same LDO / no-QSPI board fixes) |
| `src/SD.c`, `led.c`, `switches.c` | SD card, LEDs, buttons |

---

## 3. Using the board

### Modes

| LED | Mode | Stops when |
|---|---|---|
| **LED1** | Record from the PDM mics to the SD card | Button 2, the app, or `recording_duration_seconds` |
| **LED2** | Loopback: mics → actuator / headphone jack, live | Button 2, the app, or `duration` (ms) |
| **LED3** | Playback of a WAV file from the SD card, or audio streamed from the phone | Button 2, the app, or end of file |

**LED4** is on while a phone is connected.

Recordings go into the `REC/` folder on the card and are never overwritten. With the IMU on (the default), every recording also gets an IMU file with the same name: `REC/rec0001.wav` + `REC/rec0001_imu.csv` (see [IMU recording](#imu-recording)). Each is numbered one past the highest existing recording, zero-padded so they sort in order: `REC/rec0001.wav`, `REC/rec0002.wav`, ... When the phone app is connected it sets the board's clock, and names also carry the date and time: `REC/rec0042_2026-10-12_14-30-05.wav` (the clock is lost at power-off; the number always stays).

### Controls

**With the buttons**
- **Button 1** → Select mode (short press: next, long press: previous). The lit LED shows the mode.
- **Button 2** → Start / Stop

**With the OpenGUT Live app:** select, start and stop modes, pick the SD file to play, stream audio from the phone, and watch the microphones live. See [`../App/README.md`](../App/README.md).

**Hands-free with `config.json`:** export a `config.json` from the PC software ([`../Software`](../Software)) to the SD card. If it selects a mode, that mode starts at power-on.

Without `config.json` the defaults are used: 16000 Hz, both mics, record until stopped to `REC/rec####.wav`, play `playback.wav`.

### LED indications
- **Mode LED blinking** → Mode running
- **Mode LED flashes 3 times** → Mode finished
- **Mode LED blinks rapidly 5 times** → Mode failed (e.g. no SD card or file missing); select and start again
- **LED4 blinking continuously at power-on** → `config.json` is invalid (fix it in the PC software and power-cycle)

### SD card
- Format **FAT32**.
- Put WAV files to play (stimuli) in the card root; recordings appear in `REC/`.
- Playback supports 16-bit PCM WAV, mono or stereo, any sample rate the DAC supports.

### config.json

All keys are optional.

| Key | Values | Default |
|---|---|---|
| `operation_mode` | `recording` / `playback` / `loopback`: at most one `true`, which auto-starts at power-on | no auto start |
| `sampling_rate` | `8000` or `16000` | `16000` |
| `microphones` | `stereo`, `ambient_only` / `front_only` (MK1, ambient), `body_only` / `back_only` (MK2, body) | `stereo` |
| `recording_duration_seconds` | seconds, `0` = until Button 2 | `0` |
| `file_name` | recording base name (`.wav` optional, up to 31 characters) | `rec` |
| `audio_file_name` | WAV file to play | `playback.wav` |
| `duration` | loopback duration in ms, `0` = until Button 2 | `0` |
| `imu` | `true` / `false`: record the IMU next to each WAV (and offer the live IMU view) | `true` |
| `imu_rate` | IMU rate in Hz: `25`, `50`, `100`, `200`, `400` (gravity runs at up to 50 Hz) | `100` |
| `imu_accel_range` | accelerometer range in g: `2`, `4`, `8`, `16` | `4` |
| `imu_gyro_range` | gyroscope range in °/s: `125`, `250`, `500`, `1000`, `2000` | `250` |

### IMU recording
The IMU runs only while recording (or while the app shows the live IMU view), so it costs no power otherwise. `REC/rec0001_imu.csv` holds the **raw counts** in long format, one row per sample, plus clock rows that let a PC put every IMU sample on the audio's time axis:

```
# OpenGUT IMU log v1, firmware 1.2.0
# wav rec0001.wav, audio_rate_hz 16000, channels 2
# clocks: ticks = BHI360 time (1/64000 s); uptime = nRF uptime (1/32768 s); frames = audio frames recorded when a block arrived
# imu BHI360 kernel 2380, accel_range_g 4, gyro_range_dps 250, rate_hz 100, gravity_rate_hz 50, linear_accel 1, motion_events 1
# axes 1,0,0,0,-1,0,0,0,-1 (row-major, out = M * chip; z = out of skin once set), calib_flags 0x1F, ...
# scale: a, gr, la counts * accel_range_g / 32768 = g; g counts * gyro_range_dps / 32768 = deg/s
ticks,sensor,x,y,z
123456789,a,12,-40,8190
123456789,g,-3,1,0
123457429,gr,10,-38,8192
...
123520000,sync,9876543210,0,0
,audio,1600,331776,
```

| `sensor` | Row | Meaning |
|---|---|---|
| `a`, `g` | `ticks,a,x,y,z` | accelerometer / gyroscope, calibrated and remapped (z out of the skin) |
| `gr`, `la` | `ticks,gr,x,y,z` | gravity vector / linear acceleration (gravity removed), accelerometer scale |
| `am`, `nm` | `ticks,am,0,0,0` | any-motion / no-motion event |
| `acc` | `ticks,acc,sensor_id,accuracy,0` | calibration accuracy changed (0 unreliable – 3 high) |
| `sync` | `bhi_ticks,sync,uptime,0,0` | about once a second: BHI360 time (40 bit) and nRF uptime of the same interrupt edge |
| `audio` | `,audio,frames,uptime,` | every audio block: frames recorded so far and the nRF uptime when the block arrived |

`ticks` is the low 32 bits of the BHI360 clock (wraps after 18.6 h). If the SD card falls behind, IMU rows are dropped (never audio); the count is in the app and the IMU status. If the IMU failed at power-up, the file holds only an `imu unavailable` line and the audio is recorded normally.

Convert a file to seconds on the audio clock and to g and °/s with [`Software/imu_viewer/imu_convert.py`](../Software/imu_viewer/README.md#recordings-convert-and-check-sync).

### IMU calibration
Stored in the nRF flash and applied at every power-up, so it survives power-off and firmware updates (not a chip erase). Run it once per board with the [IMU viewer](../Software/imu_viewer/README.md#calibration-and-checks), device **skin side down on a level table**:

| Step | What it does |
|---|---|
| Self-test | BHI360 built-in accelerometer and gyroscope test |
| Set axes | The axis pointing up becomes +z, so z points out of the skin (right-handed; the matrix is in the IMU status and in every `_imu.csv` header) |
| Accel offsets | Fast offset compensation (FOC); needs a level surface (the viewer refuses more than 2° of tilt) |
| Gyro calibration | Gyroscope component re-trim (CRT) and offset compensation |
| Save | Stores axes and offsets (settings key `imu/cal`) |
| Clear | Deletes the stored calibration and restarts the IMU |

Calibration commands are refused while recording.

---

### Firmware updates over Bluetooth
Boards running v2.0.0 or later update without the DK. From a PC with Bluetooth, with the tool in [`../Software/ota`](../Software/ota):

```bash
python ota_update.py list
python ota_update.py upload zephyr.signed.bin --name OpenGUT-XXXX
python ota_update.py info --name OpenGUT-XXXX     # after the board restarts
```

What happens:
1. The board must be idle: no recording, loopback or playback. During a mode the upload, and a reset request, are refused (`busy`). While an upload runs, starting a mode (Button 2 or the app) is refused: the mode LED blinks and the Status flags show *updating* (bit 7).
2. The image goes to slot 1 (about 320 KB, about 35 s from a PC). Then it is marked for a **test** boot and the board restarts.
3. MCUboot checks the signature and swaps the slots (the LEDs stay off for about 30 s; **do not remove the battery now**). The swap resumes after a power loss, but a flat battery mid-swap is best avoided.
4. The new firmware confirms itself as soon as Bluetooth is up. If Bluetooth fails to start, it restarts at once and MCUboot puts the old firmware back. If it crashes or hangs before that point, the next reset (RESET button or power cycle) brings the old firmware back.

From the phone: the **OpenGUT Live** app's firmware page (⤓ in the top bar) installs the latest GitHub release, or a signed file on the phone, the same way.

**Releases** therefore carry two firmware files: `OpenGUT-Firmware-vX.Y.Z-board-v3.hex` (wired flash) and `OpenGUT-Firmware-vX.Y.Z-board-v3-update.bin` (= `zephyr.signed.bin`, signed with the release key). The app finds the update by that name.

An image signed with another key is refused by MCUboot and the old firmware keeps running. Settings, the IMU calibration and the SD card are not touched by an update.

## 4. Bluetooth protocol

The PCB advertises as `OpenGUT-XXXX` (unique per board). The phone can turn on a live 4 kHz stereo stream for visualisation. It is independent of the modes: it works while recording, during loopback, or on its own (to check the signal before recording). The SD card always keeps the full-quality recording; the stream is best effort and drops packets rather than slowing the recording.

Service `4f470001-7e2b-4c5e-9b3a-2d6f70656e47` (protocol version 3):

| Characteristic | UUID | Properties | Content |
|---|---|---|---|
| Audio | `4f470002-…` | notify | `u32 first_frame` then up to 60 frames of `int16 L, int16 R` (4 kHz, little-endian). A jump in `first_frame` means packets were dropped |
| Control | `4f470003-…` | write | `[u8 opcode][u8 request id][arguments]`, see below. A single `0x01` / `0x02` byte also starts / stops the stream |
| Status | `4f470004-…` | read, notify (1 s and on every change) | `u8 version (3), u8 flags (b0 streaming, b1 recording, b2 loopback, b3 mode running, b4 phone audio, b5 IMU present, b6 the current recording has an IMU file, b7 firmware update in progress), u8 selected_mode (0 record, 1 loopback, 2 playback), u8 channels, u16 stream_rate, u16 capture_rate, u32 sent_packets, u32 dropped_packets, u32 mode_elapsed_ms, i8 last_result, u16 playback_progress (0–1000), u8 file_length, playback file name` |
| Response | `4f470005-…` | notify | `[u8 opcode][u8 request id][i8 result][payload]`: result `0` done, `1` list entry (more follow), negative = errno |
| Audio In | `4f470006-…` | write without response | Phone → actuator audio, see below |

The stream is low-pass filtered at 1.8 kHz before downsampling, so it covers 0–1.8 kHz.

Control opcodes (enable Response notifications to receive the replies):

| Opcode | Arguments | Action | Reply payload |
|---|---|---|---|
| `0x01` / `0x02` | – | Start / stop the live stream (enable Audio notifications first) | – |
| `0x10` | `u8 mode` | Select the mode (as Button 1) | – |
| `0x11` | – | Start the selected mode (as Button 2) | – |
| `0x12` | – | Stop the running mode (as Button 2) | – |
| `0x20` | – | List the `.wav` files in the card root, then in `REC/` (names prefixed `REC/`) | one reply per file `u16 index, u32 size, name`, then a final `u16 count` |
| `0x21` | file name | Select the file Playback mode plays (until power-off); root or `REC/` | – |
| `0x22` | `u32 offset`, file name | Download a file (any type, root or `REC/`, name up to 60 characters) from `offset` | many replies with result `1`: `u32 offset, data` (up to 237 bytes each), then result `0`: `u32 file size, u32 bytes sent` |
| `0x23` | – | Cancel the running download (it ends with `-4`) | – |
| `0x24` | file name | File size, e.g. before downloading the `_imu.csv` that goes with a recording | `u32 size` |
| `0x25` | file name | Bowel-sound analysis of a recording (16 kHz, 16-bit WAV), see below | result `1`: `[0][u32 ms analysed][u32 total ms]` (progress, every 0.5 s) or `[1][36-byte event]`; then result `0`: `u32 ms analysed, u32 events, u16 × 6 kept per type, u32 time taken ms, u32 classifier ms, u32 card-read ms` |
| `0x30` | – | Start Playback from the phone (audio via Audio In) | `u16 credits, u16 frames per packet` |
| `0x31` | – | *(board → phone, unsolicited)* credits returned as packets play | `u16 credits, u16 underruns` |
| `0x32` | – | All phone audio sent: play what is queued, then stop | – |
| `0x40` | `i64 unix seconds, i16 UTC offset minutes` | Set the board clock (the app does this on connect) | – |
| `0x41` | any bytes | Echo, answered at once: Bluetooth link tests ([`../Software/ble_test`](../Software/ble_test)) | the same bytes, then `u64 board uptime, µs` |

**Phone → actuator stream.** Audio In takes packets of `u16 seq, i16 predictor L, u8 index L, i16 predictor R, u8 index R` followed by one byte per stereo frame (IMA ADPCM, left in the low nibble). 8 kHz stereo, exactly 174 frames (21.75 ms) per packet, so one packet fits one write at ATT MTU 185, the most iOS grants; the board refuses Phone start with -EMSGSIZE (-122) on a smaller MTU. About 66 kbps. The phone sends one packet per credit; the board starts with 16 credits (~350 ms buffered) and hands one back for every packet it plays, so the DAC sets the pace. If the radio stalls, the board plays silence and counts an underrun.

The app and the buttons control the same state; every change is pushed on Status. Mode and file selections are refused with `-EBUSY` (`-16`) while a mode is running.

**Downloads.** A download runs on its own low-priority thread, so other commands (cancel, stop) keep working. It is refused while a mode runs, and it stops with `-16` if a mode starts (Button 2 or the app): the recorder always has the card first. To resume after a disconnect, ask again from the number of bytes already received. About 60–70 kB/s from a PC, roughly real time for a 16 kHz stereo recording. `-5` (`EIO`) partway through means the file is damaged on the card from that point, typically a recording cut off by a power loss. The PC tool is [`../Software/board_files`](../Software/board_files).

### Bowel-sound analysis
[`src/bs_classify.c`](src/bs_classify.c) (Lithira Budvin) detects bowel sounds in a recording and sorts them into the types of Du et al. 2018: **SB** single burst, **MB** multiple bursts, **CRS** continuous random sound, **HS** harmonic sound, **CS** combination, **UNC** unclassified. Events with a loud ambient microphone (outside sound), ambient clicks (typing, tapping) or longer than 6 s (movement) are reported but marked rejected. It uses signal features only, no machine-learning model: it is a streaming C port of `ML/Models/BS-Signal-Classifier/classify_bs.py` run with `--model-thr -1`, and differs from it only where a board that sees just the past must (see the header).

Opcode `0x25` runs it on a recording on the card, with the same rules as a download (board idle; a mode starting stops it; `0x23` cancels). Each event is a 36-byte message, the layout in [`bs_classify.h`](src/bs_classify.h) (`bs_pack_event`). From a PC: `python board_files.py analyze REC/rec0001.wav --csv events.csv` ([`../Software/board_files`](../Software/board_files)).

To check the classifier against the script on the PC, without the board: [`tools/bs_pc`](tools/bs_pc) builds the same C file for the PC; on the same WAV the board and `bs_pc` give identical events.

### Other services
| Service | UUID | Content |
|---|---|---|
| Device Information | `0x180A` (standard) | Manufacturer `OpenGUT`, model `opengut-v3`, firmware revision (e.g. `2.0.0+0`, read from the running image) |
| SMP (mcumgr) | `8d53dc1d-1db7-4cd3-868b-8a527460aa84` (standard) | Firmware upload, image state, reset: used by `ota_update.py` and the app. Image and OS groups only |

### IMU service
Service `4f470101-7e2b-4c5e-9b3a-2d6f70656e47`, next to the main service. Used by the app's IMU tab and by the [IMU viewer](../Software/imu_viewer).

| Characteristic | UUID | Properties | Content |
|---|---|---|---|
| Data | `4f470102-…` | notify | `u8 seq, u8 count`, then `count` records of `u8 kind, u32 ticks, i16 x, i16 y, i16 z` (11 bytes; up to 22 per packet). `seq` restarts at 0 when a live view starts; a jump means packets were dropped |
| Control | `4f470103-…` | write | opcodes below. Errors come back as ATT errors: *procedure in progress* while recording, *not supported* with no working IMU, *value not allowed* for bad settings |
| Status | `4f470104-…` | read, notify (1 s and on every change) | `imu_status_t` in [`src/imu.h`](src/imu.h), 80 bytes: state (0 booting, 1 ready, 2 streaming, 3 error, 4 busy, 5 off), bring-up stage and error, ranges, actual rates, records sent/dropped, accuracy, last operation and result, self-test, calibration flags and offsets, axis matrix, users (b0 recording, b1 live view), IMU file open, rows written and dropped |

Record kinds: 0 accelerometer, 1 gyroscope, 2 gravity, 3 linear acceleration, 4 any-motion, 5 no-motion, 6 accuracy (`x` = sensor id, `y` = accuracy). Scale as in the IMU file.

| Opcode | Arguments | Action |
|---|---|---|
| `0x01` | none, or `u16 rate_hz, u16 accel_range_g, u16 gyro_range_dps` [`, u16 gravity_rate_hz, u8 flags`] | Start the live view; with no arguments it uses the `config.json` settings. During a recording the recording's settings are used. Flags: b0 linear acceleration, b1 motion events |
| `0x02` | – | Stop the live view (also on disconnect, or when Data notifications are turned off) |
| `0x03` | – | Restart the IMU (bring-up again) |
| `0x10` | – | Self-test |
| `0x11` | – | Accelerometer offsets (FOC), device level and still |
| `0x12` | – | Gyroscope calibration (CRT + offsets), device still |
| `0x13` | – | Save calibration and axes to flash |
| `0x14` | – | Clear the stored calibration |
| `0x15` | `i8 m[9]` (each −1, 0, 1) | Set the axis matrix, row-major, out = M · chip |

Operations run in the background; follow them in Status (`op`, `op_result`: 1 running, 0 done, negative = error).

---

## 5. Pin map (v3)

| Function | Pin |
|---|---|
| Switch 1 (MODE) | P1.10 |
| Switch 2 (START/STOP) | P0.11 |
| LED 1 / 2 / 3 / 4 | P1.11 / P1.12 / P1.13 / P1.14 |
| SD SCK / MOSI / MISO / CS | P0.14 / P1.04 / P1.03 / P0.16 |
| SD card detect | P1.07 |
| I2S BCLK / LRCLK / SDOUT / MCLK | P0.12 / P0.20 / P0.15 / P1.09 |
| PDM CLOCK / DATA | P0.21 / P1.08 |
| IMU (BHI360, I2C address 0x28) | P0.26 SDA, P0.27 SCL, P1.05 RESETN, P1.06 HIRQ |
| Debug | pad 15 SWCLK, pad 16 SWDIO, P1.00 SWO, P0.18 RESET |

MK1/MK2 share the PDM clock and data line (one on each edge): MK1 (ambient) is the left channel and MK2 (body) the right.

The v1 and v2 pin maps are in the [v1.1.0 firmware README](https://github.com/Muftee-Mysan/OpenGUT/blob/v1.1.0/Firmware/README.md#5-pin-maps).
