# IMU test (BHI360, v3 board)

A small stand-alone firmware for bringing up the **BHI360** IMU on the v3 PCB.
It streams the corrected accelerometer and gyroscope, the gravity vector, linear
acceleration, any-motion / no-motion events and calibration accuracy over Bluetooth LE
to [`Software/imu_viewer`](../../../Software/imu_viewer), which plots them live,
computes time- and frequency-domain features, and runs the calibration and checks.

This is a test on the `imu-bringup` branch. Once the IMU works, its code moves into
the main firmware (we keep **one** firmware) and this folder is removed.

## What it does
1. Pulses the IMU reset line (P1.05), then talks to the BHI360 over I2C (P0.26 SDA,
   P0.27 SCL, address 0x28, 400 kHz).
2. Checks the IDs (product 0x89, chip 0x7A). The BHI360 has no flash on this
   board, so the firmware uploads Bosch's `bsxsam` image (~88 KB, in
   [`../../lib/bhi360`](../../lib/bhi360)) into the IMU's RAM and boots it. This
   happens at every power-up and takes about 2 s.
3. Applies the calibration stored in the nRF flash (axis remap, accelerometer offsets,
   gyroscope re-trim and offsets), if there is one.
4. Advertises as `OpenGUT-IMU-XXXX`. When the viewer sends *start*, it turns on the
   corrected accelerometer, gyroscope and linear acceleration at the chosen rate
   (25–400 Hz, default 100 Hz), the gravity vector at up to 50 Hz, and the motion
   events, with the chosen ranges (default ±4 g, ±250 °/s). The IMU signals new data
   on HIRQ (P1.06).

## Calibration
Run from the viewer's calibration panel, with the device still:

| Step | What it does |
|---|---|
| Self-test | BHI360 built-in accelerometer and gyroscope test |
| Set axes | Device lying **skin side down**: the axis pointing up becomes +z, so z points out of the skin (right-handed; the matrix is in the status and the CSV header) |
| Accel offsets | Fast offset compensation (FOC) with the device skin side down on a level table |
| Gyro calibration | Gyroscope component re-trim (CRT) and offset compensation |
| Save | Stores axes and offsets in the nRF flash (`settings_storage`, key `imu/cal`); applied at every bring-up |
| Clear | Deletes the stored calibration and redoes the bring-up |

While an operation runs the state is *busy* and streaming stops; the viewer restarts it
afterwards.

| LED | Meaning |
|---|---|
| 1 | IMU firmware loaded and running |
| 2 | Streaming |
| 3 | IMU bring-up failed (the viewer shows the step and error code) |
| 4 | Computer connected |

All four flash once at power-up.

## Build and flash
From an NCS v3.2.1 shell, in this folder:
```bash
west build -b nrf52840dk/nrf52840 -d build
nrfjprog -c 125 --program build/imu/zephyr/zephyr.hex --sectorerase --verify --reset
```
SWD must run slowly on this board (`-c 125`). If `nrfjprog` cannot find the debugger
(VS Code's nRF tools hold it), use J-Link Commander at 100 kHz with `loadfile`.
Use a sector erase, not a chip erase: a chip erase also wipes the stored calibration.
Use a sector erase, not a chip erase: a chip erase also wipes the stored calibration. The build uses the main
[`nrf52840dk_nrf52840.overlay`](../../nrf52840dk_nrf52840.overlay) plus
[`imu.overlay`](imu.overlay), so the pins always match the main firmware.
To go back to the normal firmware, flash the main build again.

## BLE protocol
UUIDs share the OpenGUT base `4f47xxxx-7e2b-4c5e-9b3a-2d6f70656e47`:

| UUID | Name | Access | Content |
|---|---|---|---|
| `4f470101` | IMU service | | |
| `4f470102` | Data | notify | `[u8 seq][u8 count]` + `count` records of 11 bytes: `[u8 kind][u32 time in 1/64000 s][i16 x][i16 y][i16 z]` |
| `4f470103` | Control | write | see below |
| `4f470104` | Status | read, notify (1 s) | version 2, 70 bytes: state, bring-up step, error codes, IDs, kernel version, actual rates and ranges, records sent and dropped, accuracy, last operation and its result, self-test result, calibration flags, offsets, re-trim values, axis matrix (see `imu_status_t` in [`src/imu.h`](src/imu.h)) |

Record kinds: 0 accelerometer, 1 gyroscope, 2 gravity, 3 linear acceleration,
4 any-motion, 5 no-motion, 6 accuracy (x = BHI360 sensor id, y = accuracy 0–3).

Control commands:

| Bytes | Command |
|---|---|
| `01` | start with defaults (100 Hz, ±4 g, ±250 °/s, gravity 50 Hz, linear acceleration and events on) |
| `01 [u16 rate Hz][u16 accel g][u16 gyro °/s]` | start with these settings |
| `01 … [u16 gravity Hz][u8 flags]` | also gravity rate; flags bit 0 linear acceleration, bit 1 motion events |
| `02` / `03` | stop / redo the IMU bring-up |
| `10` `11` `12` | self-test / accelerometer offsets / gyroscope calibration |
| `13` / `14` | save calibration to flash / clear it |
| `15 [9 × i8]` | axis remap matrix, row-major, entries −1, 0, 1 (output = M × chip axes) |

Conversion: `g = raw × accel_range / 32768` (accelerometer, gravity, linear
acceleration), `°/s = raw × gyro_range / 32768`.
Accelerometer and gyroscope samples taken at the same moment carry the same timestamp.
