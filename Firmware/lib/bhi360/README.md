# Bosch BHI360 SensorAPI (vendored)

From [boschsensortec/BHI360_SensorAPI](https://github.com/boschsensortec/BHI360_SensorAPI),
commit `6b4696f` (25 Aug 2026), BSD-3-Clause (see [`LICENSE`](LICENSE)). Unmodified.

- `*.c`, `*.h`: the API sources. Left out: `bhi360_logbin.*`, `bhi360_parse.*` and
  `bhi360_api_entry.*` (PC logging and debug-print helpers).
- `firmware/Bosch_Shuttle3_BHI360_bsxsam.fw.h`: the BHI360 firmware image (accelerometer +
  gyroscope, BSX fusion, no magnetometer). The v3 board's BHI360 has no flash, so this
  image is uploaded to its RAM at every power-up.
