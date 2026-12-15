
# Synthetic Bowel Sound Generator

Python implementation of the bowel sound model of **Du et al. (2018)**, extended into a generator of labelled, noisy 2-second recordings for training bowel sound **detection** and **classification** models, and for testing **denoising** algorithms.

> Du X., Allwood G., Webberley K.M., Osseiran A., Wan W., Volikova A., Marshall B.J. "A mathematical model of bowel sound generation." *J. Acoust. Soc. Am.* 144, EL485–EL491 (2018). https://doi.org/10.1121/1.5080528

The model produces the four standard bowel sound types:

| Type | Name | What it is |
|---|---|---|
| SB | Single burst | One short click (18–58 ms) |
| MB | Multiple bursts | A train of separated clicks, gaps < 100 ms |
| CRS | Continuous random sound | Densely overlapping clicks, no clear rhythm |
| HS | Harmonic sound | Near-periodic click train with harmonic bands (whistling) |

---

## Repository contents

```
bowel_sound_model_3.py   Model (v3.0): paper equations + single-event clip generator
build_dataset.py         Dataset builder (v1.0): multi-event 2 s windows with noise + CSV labels
demo_bowel_sounds_3.py   Example plots, statistics vs. the paper's Table 1, WAV examples
requirements.txt
```

## Installation

Requires Python 3.9+ (tested on 3.12).

```bash
git clone <this-repo-url>
cd <repo>
pip install -r requirements.txt
```

---

## Quick start

### 1. Build the dataset

```bash
python build_dataset.py --out bs_synth_v1
```

This writes **1500 windows** (about a minute to build; ~1.1 GB including the clean and noise copies). The output is fully determined by `--seed`, so the same command always produces the same dataset.

| Option | Default | Meaning |
|---|---|---|
| `--out` | `bs_synth_v1` | Output folder |
| `--n` | `1500` | Number of windows |
| `--seed` | `2026` | Master seed (change it for an independent dataset) |
| `--limit` | none | Write only the first N windows, for a quick preview |

For a quick look before the full build:

```bash
python build_dataset.py --out preview --limit 20
```

Note: with the default rare-type floor (100 each of MB, CRS, HS) and 20% empty windows, `--n` must be at least about 400. Use `--limit` for small previews instead of a small `--n`.

### 2. Look at single events (optional)

```bash
python demo_bowel_sounds_3.py
```

Writes to `output_v3/`: example clips of each type with waveform and spectrogram, a flatness-vs-CIT-ratio plot reproducing the paper's Fig. 3, one WAV per type, and prints statistics next to the paper's Table 1.

### 3. Use the model directly (optional)

```python
from bowel_sound_model_3 import generate_clip

x, meta = generate_clip("HS", seed=42)      # 2.0 s clean clip, 44.1 kHz, one event
print(meta["event_onset"], meta["event_offset"], meta["n_iwc"], meta["pulse_rate"])

x, meta = generate_clip(cit_ratio=0.75)     # label derived from the CIT ratio
```

---

## Dataset format

Each window is a 2-second recording: a noise background plus zero or more non-overlapping bowel sound events. The layout follows the Kaggle bowel sound dataset (Ficek et al., 2021): **one WAV and one CSV per recording**.

```
bs_synth_v1/
  audio/
    bs_00000.wav     noisy mix: the model input (44.1 kHz, 24-bit, mono)
    bs_00000.csv     event labels for that file
    ...
  clean/bs_00000.wav   events only, same scale as the mix (denoising target)
  noise/bs_00000.wav   background only, same scale as the mix
  clips.csv            one row per window
  events.csv           one row per event, with generator parameters
  config.json          model version, builder version, all settings
```

`noisy = clean + noise`, exactly, sample for sample.

### Per-file label CSV (`audio/<id>.csv`)

```
start,end,category
0.4666,0.5108,SB
0.7768,1.0386,MB
1.1878,1.2078,SB
```

- `start`, `end`: event boundaries in seconds from the start of the window. `end` is where the last burst has decayed to 1% of its peak.
- `category`: `SB`, `MB`, `CRS` or `HS`.
- Windows with no bowel sound have a CSV with only the header row.

### `clips.csv`

| Column | Meaning |
|---|---|
| `file` | Window ID (matches `audio/<file>.wav`) |
| `split` | `train`, `val` or `test` |
| `n_events`, `n_SB`, `n_MB`, `n_CRS`, `n_HS` | Event counts |
| `n_dropped` | Planned events that did not fit in the window |
| `bg_dbfs` | Background RMS level (dBFS) |
| `rumble_db` | Rumble level (dB) above the rest of the background |
| `noise_alpha` | Coloured-noise slope (1 = pink, 2 = brown) |
| `heart_db`, `breath_db`, `transient_db` | Component levels relative to the noise bed |
| `has_transient` | Whether movement/rubbing transients are present |

### `events.csv`

| Column | Meaning |
|---|---|
| `file`, `split`, `start`, `end`, `category` | As above |
| `snr_db` | Event SNR (see below) |
| `gain` | Scale applied to the generated event |
| `n_iwc` | Number of individual bursts in the event |
| `cit_ratio` | Mean interval between bursts / burst duration |
| `pulse_rate` | 1 / mean interval (the pitch of HS events) |
| `f0`, `Td` | Burst resonant frequency (Hz) and duration (s) |
| `event_seed` | Seed to regenerate this exact event |

### Default composition (seed 2026)

| | SB | MB | CRS | HS | Empty windows |
|---|---|---|---|---|---|
| Count | 5799 | 100 | 100 | 100 | 300 of 1500 |
| Train / val / test | 4054 / 866 / 879 | 70 / 15 / 15 | 70 / 15 / 15 | 70 / 15 / 15 | |

About 4 events per window on average. Splits are 70/15/15 by window, stratified by the rarest type in each window.

**Rare types are oversampled.** In real recordings HS is about 0.09% of events (Du et al., Table 1); here MB, CRS and HS are each floored at 100 so that classification can be trained and evaluated. Report this when presenting results.

---

## How it works

### The model (`bowel_sound_model_3.py`, v3.0)

Every event is the paper's Eq. 6: a sum of N damped sinusoids ("individual wave components", IWCs), each starting at its own onset:

$$p(t) = \sum_{i=1}^{N} p_{m,i}\,\sin\!\big(2\pi f (t - t_i)\big)\,(t - t_i)^{-b}\,e^{-E/(t - t_i)}, \qquad t_i = \sum_{k \le i} T_k$$

The **type is set by the CIT ratio** (interval between bursts ÷ burst duration), as the paper proposes:

| Type | CIT ratio | Event duration (Table 1) |
|---|---|---|
| HS | 0.03–0.2, near-periodic | 73–763 ms |
| CRS | 0.2–0.8 | 119–1637 ms |
| MB | 0.8 – min(5, 0.1 s / Td), gaps < 100 ms | 100–1030 ms |
| SB | single burst | 18–58 ms |

Everything that is *not* part of a type's definition (burst frequency 270–700 Hz, burst duration and shape, jitter, chirp, amplitude trend) is drawn from the same distribution for every type, so a classifier cannot identify the type from generator artefacts.

**Departures from the paper** (details in the code docstrings):

- **Envelope parameters.** The paper's Fig. 1(f) values (E = 1, b = 5) peak at 200 ms, not the stated 3.5 ms. `calibrate_envelope()` solves for E and b from a desired peak time and decay time instead.
- **Normalised envelope**, so the pressure index controls loudness independently of burst duration.
- **HS uses low interval jitter (0.5–4%).** The harmonic bands of HS appear at multiples of the click repetition rate, which requires a near-periodic, phase-locked click train.
- **Small extensions:** frequency jitter, drift and chirp, and a weak broadband component, to make bursts less idealised.

### The dataset builder (`build_dataset.py`, v1.1)

For each window:

1. Generate a 2 s **background** (synthetic in v1): rumble below about 20 Hz, which carries most of the background power as in real recordings, plus coloured noise, heartbeat thumps (S1/S2 at 50–100 bpm, 30–120 Hz), breathing (band-limited noise modulated over 3–5 s), and occasional movement or rubbing transients. Transients are never labelled, so they act as hard negatives for a detector.
2. Decide the window's events: 20% of windows are empty; 300 windows hold one rare event (MB, CRS or HS) plus Poisson(4) SBs; the rest hold 1 + Poisson(4) SBs.
3. Generate each event with model v3.0 and place it at a random time without overlapping others (min gap 10 ms). Long events are placed first.
4. Set each event's level from its own **SNR**, drawn from a triangular distribution over −14 to 33 dB that peaks at 3 dB (median about 6.5 dB):

   SNR = mean power over the event region / mean power of the background, both within 80–2000 Hz

   The SNR is measured in the bowel sound band so that the rumble, which a detector filters out, does not count as noise.

5. Write the mix, clean and noise WAVs and the label CSV.

Two rules keep the noise from giving away the labels:

- The background is generated the same way for every window, and its level is drawn independently of the window's content.
- Windows are **not** normalised individually (that would make the noise in empty windows louder). If a mix would clip, only the events are turned down.

---

## Configuration

Settings live in two dataclasses. Edit them in code, for example:

```python
from build_dataset import BuildConfig, build

cfg = BuildConfig(n_windows=3000, empty_frac=0.3, snr_db_range=(0, 15),
                  rare_floor={"MB": 200, "CRS": 200, "HS": 200})
build("bs_synth_custom", cfg)
```

Main `BuildConfig` fields:

| Field | Default | Meaning |
|---|---|---|
| `empty_frac` | 0.20 | Share of windows with no bowel sound |
| `sb_lambda` | 4.0 | Mean of the Poisson number of extra SBs per window |
| `rare_floor` | 100 each | Number of MB, CRS and HS events |
| `snr_db_range` | (−14, 33) | Per-event SNR range |
| `snr_db_mode` | 3.0 | Peak of the triangular SNR distribution; `None` draws uniformly |
| `snr_band` | (80, 2000) | Band the SNR is measured in (Hz) |
| `bg_dbfs_range` | (−42, −32) | Background RMS level range (full band, rumble included) |
| `rumble_db_range` | (8, 35) | Rumble level above the rest of the background |
| `p_transient` | 0.35 | Chance that a window contains movement transients |

Model settings are in `SynthConfig` in `bowel_sound_model_3.py` (frequency range, burst duration, jitter ranges, and so on).

---

## Reproducibility and versioning

- Every window and every event is seeded, so a dataset can be regenerated exactly from its seed and config.
- `config.json` records `model_version`, `builder_version` and all settings. Each event's metadata also carries the model version.
- **Model v3.0 is frozen.** Any change to the generator or its defaults should bump `MODEL_VERSION`; any change to the builder should bump `BUILDER_VERSION`.

Generated datasets are large; keep them out of git (see `.gitignore`) and share the command and seed instead, or upload a release archive.

---

## Limitations and planned work

- **Placeholder values.** The empty-window fraction and events-per-window distribution are estimates. The SNR distribution and the rumble level were set from the Kaggle bowel sound dataset in v1.1 (in-band event SNR there: 5% / 50% / 95% = −9 / 6.5 / 26 dB; the 80–2000 Hz band holds a median of −26 dB of the background power).
- **Synthetic noise only (v1).** v2 will replace the background with real noise taken from the gaps between annotated events in the Kaggle dataset, keeping the same file format.
- **Clean bursts are more tonal than real bowel sounds**, and each event in a window gets its own frequency, whereas sounds from one person tend to share a similar frequency.
- **Events never cross the window edge**, unlike real fixed windows cut from long recordings.
- **Class ranges come from one study** (10 fasting participants, right lower quadrant).

## References

- Du X. et al. (2018). A mathematical model of bowel sound generation. *J. Acoust. Soc. Am.* 144, EL485–EL491.
- Du X. et al. (2018). Bowel sounds identification and migrating motor complex detection with low-cost piezoelectric acoustic sensing device. *Sensors* 18, 4240.
- Ficek J. et al. (2021). Analysis of gastrointestinal acoustic activity using deep neural networks. *Sensors* 21, 7602. Dataset: https://www.kaggle.com/datasets/robertnowak/bowel-sounds (CC BY-NC 4.0; not included in this repository).
