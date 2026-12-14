# OpenGUT IMU viewer

Live view, calibration and checks for the BHI360 IMU of an OpenGUT **v3** board running
firmware **1.2.0 or newer** (the board's [IMU service](../../Firmware/README.md#imu-service)
over Bluetooth LE), plus tools for the `_imu.csv` files recorded next to each WAV.

- **Time domain:** the last N seconds of ax, ay, az, |a| (g), gx, gy, gz, |g| (°/s),
  linear acceleration lx, ly, lz, |l| (g, gravity removed) and the gravity vector (g)
- **Frequency domain:** Welch power spectrum of each channel over the same window
- **Feature table:** for every channel:
  - Time domain: mean, std, RMS, min, max, peak-to-peak, skewness, kurtosis, zero-crossing rate
  - Frequency domain: dominant frequency and its power, spectral centroid, bandwidth,
    95 % edge frequency, normalised spectral entropy, total power, and band power in
    0.1–1, 1–3, 3–10 and 10 Hz–Nyquist
- **Fixed plot scales:** the y-axes never auto-adjust. Choose the scale with *Plot scale*
  (accel ±0.01–2 g, default ±0.1 g; gyro ±1–250 °/s, default ±10 °/s). The mouse wheel
  over a plot zooms its y-axis; *Reset view* returns to the selected scale.
- **Zero:** subtracts each channel's average over the last second (gravity, gyro offset)
  so small movements fit a small scale. It is a single fixed offset, taken when you press
  it (or once, 1 s after *Start*, with *Zero on start*). It only affects the plots: the
  features, spectra and CSV use the absolute values.
- **Event log:** any-motion / no-motion events, accuracy changes, calibration and check results
- **Record CSV:** long format `t_s,sensor,x,y,z` (sensor = accel, gyro, gravity,
  linear_accel, any_motion, no_motion, accuracy), with a `#` header giving the ranges,
  rates and axis matrix

## Calibration and checks
The panel runs the board's calibration (what each step does: [firmware README](../../Firmware/README.md#imu-calibration))
and checks it on live data. The calibration is stored on the board, so this is needed once
per board (and again after a chip erase). Order for a new board:

Or run steps 1–4 in one go: `imu_viewer.py --test calibrate` (device skin side down on a level table).

1. **Self-test**
2. **Set axes**: device skin side down on a level table. +z then points out of the skin.
3. **Accel offsets**, then **Gyro calibration** (device still, skin side down)
4. **Save to board**
5. **Still check** (10 s): accelerometer noise, gyroscope bias and noise, |a| = 1 g,
   gravity vector agrees with the accelerometer
6. **Six-position check**: follow the prompts; each face up in turn, captured
   automatically after 2 s still. Checks offset (±0.02 g), scale (±2 %) and that each
   axis points where it should (catches a wrong remap).
7. **Rotation check**: device flat and still, then turn it 90° on the table and hold
   still. The integrated gyroscope z must be 90° ± 5 %.

Each check saves a JSON report (with the board status) in `reports/`. Limits are in
[`imu_checks.py`](imu_checks.py).

The feature definitions are in [`imu_features.py`](imu_features.py). They are plain
numpy/scipy, so they can also be run on a saved CSV, and later ported to the firmware.

## Setup (Windows, Python 3.12 or newer, PC with Bluetooth)
```bash
cd Software/imu_viewer
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Run
```bash
.venv\Scripts\python imu_viewer.py                 # GUI: Connect, pick rate/ranges, Start
.venv\Scripts\python imu_viewer.py --autoconnect   # connect straight away
.venv\Scripts\python imu_viewer.py --accel-scale 0.05 --gyro-scale 5 --no-zero   # other start-up scales
.venv\Scripts\python imu_viewer.py --headless -s 10 --csv test.csv   # no GUI: stream 10 s, print stats and features
.venv\Scripts\python imu_viewer.py --test selftest      # BHI360 self-test
.venv\Scripts\python imu_viewer.py --test still -s 10   # still check, device lying flat
.venv\Scripts\python imu_viewer.py --test calibrate     # self-test, axes, offsets, gyro, save (level, skin side down)
.venv\Scripts\python imu_viewer.py --test soak -s 1800  # 30 min stream; fails if any data was lost
```
Defaults: 100 Hz, ±4 g, ±250 °/s (`--rate`, `--accel-range`, `--gyro-range`).
Headless runs exit with 0 on pass, 1 on fail, 2 if the board was not found or the IMU failed.
If the board is not found, check that LED 4 is off (the board accepts one connection, so
close the phone app first) and that it advertises as `OpenGUT-XXXX`. With several boards
nearby the viewer tries the strongest signal first and skips boards without the IMU service
(older firmware); `--address` picks one. During a recording the live view works but uses the
recording's settings, and calibration commands are refused.

## Recordings: convert and check sync
Each recording `REC/recNNNN….wav` has a `REC/recNNNN…_imu.csv` with raw counts and clock
rows (format: [firmware README](../../Firmware/README.md#imu-recording)).

```bash
# t_s,sensor,x,y,z in g and deg/s, t_s = seconds from the WAV's first sample
.venv\Scripts\python imu_convert.py E:\REC\rec0012_2026-12-14_15-02-11_imu.csv
.venv\Scripts\python imu_convert.py "E:\REC\*_imu.csv" --report   # clock fit only: IMU clock error, audio rate, gaps
```

The converter fits the BHI360 clock to the nRF clock (sync rows) and the audio frames to the
nRF clock (audio rows), so every IMU sample lands on the WAV's own time axis, drift included.
The report shows the IMU clock error in ppm (+ = BHI360 fast; about +2800 ppm is normal),
the measured audio rate, and any gaps.

**Sync check with taps:** record with 2–3 firm taps on the device near the start and again
near the end, then

```bash
.venv\Scripts\python imu_sync_check.py E:\REC\rec0012_2026-12-14_15-02-11.wav
```

It finds each tap in the body microphone and in the accelerometer, pairs them, and prints the
offset per tap and the drift. Pass: every offset within ±20 ms.
