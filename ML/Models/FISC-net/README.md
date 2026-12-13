# FISC-Net(v1) — Bowel Sound Classifier (bowel sound vs. no bowel sound)

This is an **independent re-implementation** of the CNN architecture described in:

- Mutlu, E., Serbes, G. (2023). *FISC-Net: Classification of Auscultation Sounds on an Edge Device.* IMSA 2023. https://doi.org/10.1109/IMSA58542.2023.10217510
- Mutlu, E., Hüseyin, V., Serbes, G. (2024). *Bridging Auscultation and Tiny Machine Learning: A Digital Stethoscope Leveraging CNNs on an Embedded Device for Organ Sound Analysis.* (FISC-Netv1) https://doi.org/10.18280/ts.410521

The authors' original code is **not public**. Everything here was built from the architecture and hyperparameters they published (Table 2 / Figure 5 in the second paper), scoped down to the binary **bowel sound vs. no bowel sound** task on the Ficek et al. Kaggle dataset. Anywhere the paper doesn't specify an exact detail (dense layer width, exact `n_fft`, augmentation specifics), this code uses a documented, practical default — check the comments in `config.py` and `model.py` and tune them against your own validation results.

## Architecture (as published)

| Component | Spec |
|---|---|
| Conv layers | 5x Conv2D, 16 filters, 3×3 kernel, stride 1×1, ReLU |
| Pooling | Max-pooling 2×2 |
| Dropout | rate 0.5 |
| Output | Dense + Softmax (here: sigmoid for binary) |
| Loss | Categorical cross-entropy (binary cross-entropy for 2-class) |
| Optimizer | Adam |
| Input features | Mel-spectrogram (STFT → Mel filterbank), Tukey window, hop length 64 |
| Clip length | 4s in the original paper; set to **2s** here to match your recordings |
| Edge deployment | Quantization-aware training → TFLite (paper: 17.5 MB → 4.4 MB, ~99%→~90% acc depending on class) |
| Bowel filter (post-hoc signal cleanup) | 6th-order Butterworth band-pass, 20–150 Hz |

## Project layout

```
fiscnet_bowel/
├── config.py          # <-- start here: point this at your CSV columns & paths
├── preprocessing.py   # CSV + wav -> mined clips -> Mel-spectrogram PNGs
├── model.py            # FISC-Netv1 architecture
├── train.py            # trains + evaluates the model
├── quantize.py         # QAT + TFLite export for edge deployment
├── inference.py         # run the trained model on a new recording
├── requirements.txt
└── data/features/        # auto-generated spectrogram images (created by preprocessing.py)
```

Raw audio is read in place from `../../datasets/bowel-sounds/data`. That
folder contains paired files such as `53_c.wav` and `53_c.csv`; no data copy
or combined metadata CSV is needed.

## 1. Set up

```bash
cd fiscnet_bowel
pip install -r requirements.txt
```

The configured bowel-sounds dataset needs no setup beyond keeping those paired
`.wav` and `.csv` files in `datasets/bowel-sounds/data`.

## 2. Point the code at your CSV's actual columns

The included dataset's binary mapping is already configured:

- bowel sound: `a`, `b`, `bc`, `d`, `m`, `s`
- no bowel sound: `o`, missing/`NaN`, and event-free audio

For a different combined-metadata dataset, edit:

```python
COL_FILENAME = "filename"     # which column names the .wav file
COL_START = "start_time"      # segment start (seconds)
COL_END = "end_time"          # segment end (seconds)
COL_LABEL = "label"           # the label for that segment
POSITIVE_LABEL_VALUES = {...} # every label value that counts as "bowel sound"
```

`preprocessing.py` will also try common aliases (`file`, `onset`, `begin`, `class`, etc.) automatically, but explicit is safer than implicit — check the printed column list if it raises a `KeyError`.

**How clips are built:** `CLIP_DURATION` is set to 2.0s to match your recordings. Since your files are already close to that length, `preprocessing.py` uses **whole-file mode** automatically: each recording becomes exactly one clip, labeled `bowel_sound` if any of its CSV rows is a positive annotation, else `no_bowel_sound`. (If some of your files are noticeably longer than 2s, those are handled with the older windowed-mining logic instead — a positive window centered on each event, negative windows sampled from event-free stretches — controlled by `WHOLE_FILE_MODE_MARGIN` in `config.py`.) Adjust `NEGATIVE_PER_POSITIVE` in `config.py` to change the class balance in windowed mode.

## 3. Extract features

```bash
python preprocessing.py
```

This populates:
```
data/features/bowel_sound/*.png
data/features/no_bowel_sound/*.png
```

Each preprocessing run replaces the generated PNGs in these two directories.
This prevents an earlier label configuration from being mixed into a new run.

Spot-check a few images — they should look like the paper's Figure 7 (Mel-spectrograms with energy concentrated in low frequencies for bowel sounds).

The model expects these PNG pixels normalized to `[0, 1]`; this is performed
by the training and inference code, not by a preprocessing layer inside the
neural-network graph. This keeps the model compatible with standard QAT.

## 4. Train

```bash
python train.py
```

Trains FISC-Netv1, does early stopping on validation loss, prints a classification report + confusion matrix on the held-out test split, and saves:
- `models/fiscnet_best.keras` (best checkpoint by val loss)
- `models/fiscnet_final.keras`
- `models/history.json`

## 5. Quantize for edge deployment (optional, matches the paper's TinyML step)

```bash
python quantize.py
```

Produces `models/fiscnet_qat.tflite`, a quantized model suitable for a Raspberry Pi or similar edge device, roughly matching the paper's reported ~4x size reduction.

## 6. Run inference on a new recording

```bash
python inference.py path/to/new_recording.wav
# or, using the quantized model:
python inference.py path/to/new_recording.wav --tflite models/fiscnet_qat.tflite --save-filtered
```

This slides a window across the recording, classifies each window, and (with `--save-filtered`) writes out the Butterworth band-pass-filtered audio for every window classified as `bowel_sound`, mirroring the paper's signal-cleanup step.

## Notes / things worth tuning

- **`N_FFT`**: the paper reports `n_fft = sample_rate × clip_duration` (i.e. one FFT over the whole 4-second clip), which is unusual for a standard STFT-based Mel-spectrogram pipeline and impractical at default settings. This code uses `N_FFT = 1024` as a practical substitute — increase it if your validation accuracy is poor and you want finer frequency resolution.
- **Dense head size**: not specified in the paper; `DENSE_UNITS = 64` in `model.py` is a reasonable default for a 128×128 input — tune based on overfitting/underfitting.
- **Small dataset performance**: the original paper trained on only 146 short recordings and still saw a fairly low bowel-sound precision (0.79–0.88 depending on quantization) — bowel sounds are quiet and easily masked by ambient noise, so expect to need real data augmentation (time-stretch, noise injection, pitch shift — all mentioned in the paper as future work) if your Kaggle dataset is similarly small.
