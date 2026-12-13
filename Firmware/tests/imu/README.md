# IMU test (BHI360, v3 board)

A small stand-alone firmware for bringing up the **BHI360** IMU on the v3 PCB.
It streams the six readings (accelerometer x/y/z, gyroscope x/y/z) over Bluetooth LE
to [`Software/imu_viewer`](../../../Software/imu_viewer), which plots them live
and computes time- and frequency-domain features.

This is a test on the `imu-bringup` branch. Once the IMU works, its code moves into
the main firmware (we keep **one** firmware) and this folder is removed.

## What it does
1. Pulses the IMU reset line (P1.05), then talks to the BHI360 over I2C (P0.26 SDA,
   P0.27 SCL, address 0x28, 400 kHz).
2. Checks the IDs (product 0x89, chip 0x7A). The BHI360 has no flash on this
   board, so the firmware uploads Bosch's `bsxsam` image (~88 KB, in
   [`../../lib/bhi360`](../../lib/bhi360)) into the IMU's RAM and boots it. This
   happens at every power-up and takes about 2 s.
3. Advertises as `OpenGUT-IMU-XXXX`. When the viewer sends *start*, it turns on the
   corrected accelerometer and gyroscope at the chosen rate (25–400 Hz) and range.
   The IMU signals new data on HIRQ (P1.06).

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
SWD must run slowly on this board (`-c 125`). The build uses the main
[`nrf52840dk_nrf52840.overlay`](../../nrf52840dk_nrf52840.overlay) plus
[`imu.overlay`](imu.overlay), so the pins always match the main firmware.
To go back to the normal firmware, flash the main build again.

## BLE protocol
UUIDs share the OpenGUT base `4f47xxxx-7e2b-4c5e-9b3a-2d6f70656e47`:

| UUID | Name | Access | Content |
|---|---|---|---|
| `4f470101` | IMU service | | |
| `4f470102` | Data | notify | `[u8 seq][u8 count]` + `count` records of 11 bytes: `[u8 kind 0=accel 1=gyro][u32 time in 1/64000 s][i16 x][i16 y][i16 z]` |
| `4f470103` | Control | write | `01` start with defaults (200 Hz, ±8 g, ±2000 °/s); `01 [u16 rate Hz][u16 accel g][u16 gyro °/s]` start; `02` stop; `03` redo IMU bring-up |
| `4f470104` | Status | read, notify (1 s) | state, bring-up step, error codes, IDs, kernel version, actual rates and ranges, records sent and dropped (see `imu_status_t` in [`src/imu.h`](src/imu.h)) |

Conversion: `g = raw × accel_range / 32768`, `°/s = raw × gyro_range / 32768`.
Accelerometer and gyroscope samples taken at the same moment carry the same timestamp.
