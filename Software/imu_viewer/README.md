# OpenGUT IMU viewer

Live view of the BHI360 accelerometer and gyroscope streamed over Bluetooth LE by the
IMU test firmware ([`Firmware/tests/imu`](../../Firmware/tests/imu)).

- **Time domain:** the last N seconds of ax, ay, az, |a| (g) and gx, gy, gz, |g| (°/s)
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
- **Record CSV:** one row per sample with all six readings (`t_s, ticks, ax_g … gz_dps`)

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
```
If the board is not found, check that LED 4 is off (no other app connected) and that
the board is advertising as `OpenGUT-IMU-XXXX`.
