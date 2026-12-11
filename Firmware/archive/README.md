# Firmware history

Earlier firmware kept for reference. **For a board, use the current firmware in [`../`](..)**; it supports v1, v2 and v3. These folders are not maintained and may not build with the current SDK.

| Folder | Date | Board | What it was |
|---|---|---|---|
| [`2026-03_dk-prototype`](2026-03_dk-prototype) | Mar 2026 | nRF52840 DK | First prototype: plays a gut-sound WAV from the SD card through I2S, on the dev kit before any OpenGUT PCB existed |
| [`2026-04_button-based`](2026-04_button-based) | Apr 2026 | v1 | First PCB firmware: buttons select Record / Loopback / Playback. Published as "Firmware 1" (10 Apr 2026) |
| [`2026-04_ui-based`](2026-04_ui-based) | Apr 2026 | v1 | Variant whose mode and settings come from `config.json` written by the desktop software |
| [`2026-05_bring-up-tests`](2026-05_bring-up-tests) | May 2026 | v1, v2 | Ten step-by-step hardware tests (VDD, buttons and LEDs, SD write and read-back, PDM to SD, I2S sine, WAV playback, real-time feedback, full integration). `common/` has an overlay per board: `V1`, `V1.5` (= v2), `V2` |
| [`2026-05_button-based_v2-board`](2026-05_button-based_v2-board) | May 2026 | v2 | The button-based firmware ported to the v2 pin map |
| *current firmware v1.0.0* | Oct 2026 | v3 | Both variants merged into one firmware, plus Bluetooth LE and the OpenGUT Live app. See [`../`](..) |
| *current firmware v1.1.0* | Dec 2026 | v1, v2, v3 | One firmware for every board, picked by a board overlay at build time |
