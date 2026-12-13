# BS-Signal-Classifier

Finds bowel sounds (BS) in recordings from the OpenGut device using the signal
itself, rejects outside noise, and sorts each bowel sound into the types of
Du et al. (Sensors 2018): SB, MB, CRS, HS, plus CS (a mix of types) and UNC
(60–200 ms, between SB and CRS).

There is no neural network in this folder. A trained FISC-net model can be
added as an optional extra check (the "model gate"). The gate's code and
model are in [`../FISC-net-SP-device`](../FISC-net-SP-device).

Recordings are stereo WAV files: right channel = body microphone, left
channel = ambient (room) microphone.

## Files

| File | What it does |
|---|---|
| `classify_bs.py` | The classifier: detection, rejection and BS types (see below) |
| `plot_bs_types.py` | Example plots of each type from `classify_bs.py` output, in the style of Du et al. Fig. 2 |
| `analyze_signal.py` | Earlier detector that uses the signal only, with no types |
| `plot_channels.py` | Waveform and spectrogram of both microphones, one above the other |
| `audiosep_compare.py` | Test: does AudioSep (sound separation from a text query) help find BS? |

The annotator ([`../../annotator`](../../annotator/server.py)) uses
`classify_bs.py` to list events, so each one can be marked correct or wrong.

## How `classify_bs.py` works

1. **Band-pass** the body microphone to 100–1500 Hz, then measure its level (dB) every 2.5 ms.
2. **Threshold.** A pulse is a burst louder than the threshold. Pulses less than 100 ms apart form one event.
   - **Adaptive** (no `--reference`): `--bg-margin` dB above the running background, where the
     background is the `--bg-pct` percentile over the last `--bg-window` s. It follows each
     recording's own gain and noise, so no calibration recording is needed.
   - **Reference** (`--reference thigh.wav`): the 99th-percentile level of a recording made on
     still skin away from the abdomen, plus `--margin` dB. Only valid for the same session and gain.
3. **Reject** events that are not bowel sounds, in this order:
   - `clipped`: a raw sample on either microphone at or above `--clip-level` of full scale (a knock on the device)
   - `ambient`: the ambient microphone is loud for at least 30 % of the event (room sound)
   - `click`: a short event that coincides with a 1–6 kHz click on the ambient microphone (typing, tapping)
   - `too long`: longer than `--max-dur` s (movement)
   - `model`: the FISC-net score never reaches `--model-thr` (only when the model gate is on)
4. **Classify** each event that is kept, from its pulse durations, the gaps between pulses and a harmonic test.

## Usage

Run from this folder. The recordings can be anywhere; the team's are in
`../FISC-net-SP-device/data/` (not in git).

```bash
# adaptive threshold, no model gate (works without a trained model)
python classify_bs.py path/to/rec*.wav --bg-window 30 --bg-pct 20 --bg-margin 28 --model-thr -1

# with a same-session reference recording, and the model gate on
python classify_bs.py path/to/rec*.wav --reference path/to/thigh.wav

# example plots of each type, from the output folder above
python plot_bs_types.py path/to/rec0048.wav --events-dir data/analysis_bs_types
```

`--bg-margin 28` was calibrated on the nadha recordings (background ≈ −79 dB)
so that the adaptive threshold matches the earlier `thigh.wav` threshold
(−51.3 dB). Choose the final value from annotator labels (precision of the
kept events).

The model gate needs `../FISC-net-SP-device/models_floor_1s/` (the model,
`norm_stats.npz` and `thresholds.json`). Without them, use `--model-thr -1`.

Annotator, from the repository root:

```bash
python annotator/server.py --data path/to/recordings --reference none \
  --bg-window 30 --bg-pct 20 --bg-margin 28 --model-thr -1
```

## Outputs

These go to `--out` (default `data/analysis_bs_types/`, not in git). For each recording:

| File | Contents |
|---|---|
| `<name>_bs_events.csv` | Every event: times, pulse count, type, f0, peak level, and the rejection reason (empty = kept) |
| `<name>_<TYPE>.wav` | Up to `--max-listen` kept events of each type, played one after another |
| `<name>_timeline.csv/png` | Events of each type and a sound index per `--bin` s |
| `summary.csv` | One row per recording: BS per minute, type counts and rejection counts |

## Limits of the device

The body microphone records well only up to about 500 Hz, and its resonance
near 360 Hz colours every sound. Durations and gaps (SB, MB, CRS) are measured
reliably. Harmonics above about 1 kHz are lost, so HS may be missed. Each
recording can also start with a pop (full scale on both microphones in the
first 10 ms); `--skip-start 1` (the default) ignores it.
