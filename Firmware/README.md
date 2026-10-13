# OpenGUT Firmware

One firmware for the **OpenGUT_BT840F** PCB (Fanstel BT840F module, nRF52840). It records the two PDM microphones to the SD card, plays audio to the haptic actuator through the PCM5102A DAC, loops the microphones back to the actuator live, and talks to the **OpenGUT Live** Android app over Bluetooth LE.

- Built with **nRF Connect SDK (NCS) v3.2.1** (Zephyr 4.2)
- Current version: see [`VERSION`](VERSION)

---

## 1. Flash a ready-made firmware (no build tools needed)

### What you need
- The OpenGUT PCB with a charged battery (or another supply on the battery connector)
- An **nRF52840 DK** (used as the programmer) and its USB cable
- The 10-pin 1.27 mm SWD cable (DK **Debug Out** → PCB **Debug In**)
- `OpenGUT-Firmware-vX.Y.Z.hex` from the [latest release](https://github.com/Muftee-Mysan/OpenGUT/releases/latest)

### Wiring
1. Plug the DK into your computer (the USB port next to the DK's power switch) and switch the DK **on**.
2. Connect the 10-pin cable from the DK's **Debug Out** header to the PCB's **Debug In** header.
3. **Power the PCB.** The DK only programs an external board when it sees power on it; otherwise it programs its own chip.

### Option A: nRF Connect for Desktop (graphical)
1. Install [nRF Connect for Desktop](https://www.nordicsemi.com/Products/Development-tools/nRF-Connect-for-Desktop) and open the **Programmer** app.
2. Select the DK in the device list (top left).
3. **Add file** → choose `OpenGUT-Firmware-vX.Y.Z.hex`.
4. Click **Erase & write**. When it finishes, the PCB restarts: all four LEDs light briefly, then LED1 stays on.

### Option B: command line
Install the [nRF Util](https://www.nordicsemi.com/Products/Development-tools/nRF-Util) `device` command (or the older nRF Command Line Tools with `nrfjprog`), then:

```bash
# nRF Util
nrfutil device program --firmware OpenGUT-Firmware-vX.Y.Z.hex --options chip_erase_mode=ERASE_RANGES_TOUCHED_BY_FIRMWARE
nrfutil device reset

# or nrfjprog
nrfjprog --program OpenGUT-Firmware-vX.Y.Z.hex --sectorerase --verify --reset
```

`--sectorerase` (or `ERASE_RANGES_TOUCHED_BY_FIRMWARE`) keeps the chip's UICR settings intact.

### Check it worked
After a reset the board shows all LEDs for half a second, then **LED1** (Record mode). On a phone, the **OpenGUT Live** app (or nRF Connect for Mobile) should find a device called `OpenGUT-XXXX`.

### Troubleshooting
| Symptom | Fix |
|---|---|
| `Unable to connect to a debugger` | Close other tools using the DK (nRF Connect for VS Code, another Programmer window), unplug and re-plug the DK's USB. |
| The DK programs itself instead of the PCB | The PCB is not powered: check the battery and the PCB power switch. |
| `Access protection is enabled` | Run `nrfjprog --recover` (or *Erase all* in the Programmer). This erases the whole chip, then flash again. |
| Board does nothing after flashing | Press the PCB's RESET button or power-cycle it. |

---

## 2. Build from source

1. Install **nRF Connect SDK v3.2.1** and its toolchain. The easiest way is [nRF Connect for VS Code](https://www.nordicsemi.com/Products/Development-tools/nRF-Connect-for-VS-Code): *Manage SDKs → v3.2.1*, *Manage toolchains → v3.2.1*.
2. Build this folder for the board target **`nrf52840dk/nrf52840`**. The overlay [`nrf52840dk_nrf52840.overlay`](nrf52840dk_nrf52840.overlay) is applied automatically and maps everything to the OpenGUT PCB.
   - **VS Code:** *Add build configuration* → board `nrf52840dk/nrf52840` → *Build*.
   - **Command line** (from an NCS toolchain shell):
     ```bash
     west build -b nrf52840dk/nrf52840 -d build path/to/OpenGUT/Firmware
     ```
3. Flash with the DK wired as above: `west flash` (or *Flash* in VS Code). The image is `build/merged.hex`, the same file the releases provide.

### Board notes (why the overlay looks the way it does)
- **Regulators:** the PCB has no DC/DC inductors, so both regulators run in LDO mode (`&reg0` disabled, `&reg1` LDO). The chip runs in normal-voltage mode from the 3.0 V CPVDD LDO.
- **QSPI is disabled:** the DK's QSPI flash pins (P0.17, P0.19–P0.23) would clash with the I2S LRCLK and PDM CLOCK.
- **32 kHz clock:** the internal RC oscillator, calibrated (`CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC`).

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

Recordings go into the `REC/` folder on the card and are never overwritten. Each is numbered one past the highest existing recording, zero-padded so they sort in order: `REC/rec0001.wav`, `REC/rec0002.wav`, ... When the phone app is connected it sets the board's clock, and names also carry the date and time: `REC/rec0042_2026-10-12_14-30-05.wav` (the clock is lost at power-off; the number always stays).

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

---

## 4. Bluetooth protocol

The PCB advertises as `OpenGUT-XXXX` (unique per board). The phone can turn on a live 4 kHz stereo stream for visualisation. It is independent of the modes: it works while recording, during loopback, or on its own (to check the signal before recording). The SD card always keeps the full-quality recording; the stream is best effort and drops packets rather than slowing the recording.

Service `4f470001-7e2b-4c5e-9b3a-2d6f70656e47`:

| Characteristic | UUID | Properties | Content |
|---|---|---|---|
| Audio | `4f470002-…` | notify | `u32 first_frame` then up to 60 frames of `int16 L, int16 R` (4 kHz, little-endian). A jump in `first_frame` means packets were dropped |
| Control | `4f470003-…` | write | `[u8 opcode][u8 request id][arguments]`, see below. A single `0x01` / `0x02` byte also starts / stops the stream |
| Status | `4f470004-…` | read, notify (1 s and on every change) | `u8 version (2), u8 flags (b0 streaming, b1 recording, b2 loopback, b3 mode running, b4 phone audio), u8 selected_mode (0 record, 1 loopback, 2 playback), u8 channels, u16 stream_rate, u16 capture_rate, u32 sent_packets, u32 dropped_packets, u32 mode_elapsed_ms, i8 last_result, u16 playback_progress (0–1000), u8 file_length, playback file name` |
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
| `0x30` | – | Start Playback from the phone (audio via Audio In) | `u16 credits, u16 frames per packet` |
| `0x31` | – | *(board → phone, unsolicited)* credits returned as packets play | `u16 credits, u16 underruns` |
| `0x32` | – | All phone audio sent: play what is queued, then stop | – |
| `0x40` | `i64 unix seconds, i16 UTC offset minutes` | Set the board clock (the app does this on connect) | – |

**Phone → actuator stream.** Audio In takes packets of `u16 seq, i16 predictor L, u8 index L, i16 predictor R, u8 index R` followed by one byte per stereo frame (IMA ADPCM, left in the low nibble). 8 kHz stereo, up to 236 frames (29.5 ms) per packet, about 66 kbps. The phone sends one packet per credit; the board starts with 16 credits (~470 ms buffered) and hands one back for every packet it plays, so the DAC sets the pace. If the radio stalls, the board plays silence and counts an underrun.

The app and the buttons control the same state; every change is pushed on Status. Mode and file selections are refused with `-EBUSY` (`-16`) while a mode is running.

---

## 5. Pin map (OpenGUT_BT840F, v3)

| Function | Pins |
|---|---|
| Debug | pad 15 SWCLK, pad 16 SWDIO, P1.00 SWO, P0.18 RESET |
| Switches | P1.10 Switch 1, P0.11 Switch 2 |
| LEDs | P1.11 LED 1, P1.12 LED 2, P1.13 LED 3, P1.14 LED 4 |
| SD card (SPI) | P0.14 SCK, P1.03 MISO, P1.04 MOSI, P0.16 CS, P1.07 SW DETECT |
| I2S DAC (PCM5102A) | P0.20 LRCLK, P0.15 SDOUT, P0.12 BCLK, P1.09 MCLK |
| PDM mics | P0.21 CLOCK, P1.08 DATA (MK1 ambient = left, MK2 body = right) |
| IMU (BHI360, not used by firmware) | P0.26 SDA, P0.27 SCL, P1.05, P1.06 |
