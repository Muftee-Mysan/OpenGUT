# BS-SED-UNet

Frame-level bowel-sound (BS) vs non-BS detection. This is an independent PyTorch
re-implementation of the sound-event-detection branch of:

> Zhang, Tian, et al. "Toward Practical Colorectal Cancer Diagnosis: A Bowel-Sound-Based
> System With Portable Sensor and On-Board Lightweight AI Model." *IEEE IoT Journal* 12(21), 2025.

The paper's CRC head and CRC pseudo-label attention are left out. The authors' code
is not public.

## Pipeline

| Step | What happens |
|---|---|
| Signal | Resample to 8 kHz, peak-normalise, 5th-order Butterworth band-pass 80–2000 Hz (the paper used 10–1000 Hz; 80–2000 scored better here) |
| Clips | 5 s windows, 50% overlap. The Kaggle recordings are 2 s long, so each one is periodically extended to 5 s, as the paper does |
| Features | 20 ms Hamming frames every 10 ms → 40 log-Mel → 40 MFCC → z-score. One clip = 500 frames |
| Model | U-Net of BS-Blocks (1×1 squeeze → 3×3 → 1×1 expand, residual), 3 down / 3 up, frame-wise SED head. 151.6K parameters / 700.7M FLOPs per 5 s clip with the full decoder |
| Stage A1 | Supervised frame SED, BCE weighted for the ~6.5% positive frames |
| Stage A2 | SED plus masked-MFCC reconstruction (15% of frames masked), encoder frozen, α 1.0 → 0.5 |
| Stage B | Frame loss plus clip-level loss with linear-softmax pooling Σp²/Σp, lower encoder LR |
| Augmentation | Time shift, FilterAugment, Mixup, Gaussian noise |
| Post-processing | Same as FISC-net: median smoothing, drop runs shorter than 2 frames, bridge 1-frame gaps |

Labels and predictions use the same 10 ms timeline as FISC-net. The recording split
also matches FISC-net: same seed, same stratification, 1027 train / 257 val / 322 test.
Test results from the two models can therefore be compared directly.

## Usage

```bash
python preprocessing.py            # ~10 s; writes data/clips.npz, data/recordings.csv, models/norm_stats.npz
python train.py                    # all stages; writes models/bs_sed_unet_final.pt and test_metrics.json
python train.py --stages B         # rerun one stage from models/bs_sed_unet_full.pt
python evaluate.py --split test    # frame, event and recording metrics
python inference.py rec.wav        # per-frame CSV plus detected events
python export_onnx.py              # fixed (1, 500, 40) ONNX for STM32Cube.AI (needs `pip install onnx`)
```

Set `CUDA_VISIBLE_DEVICES=` to force the CPU. A full run takes about 30 min on the CPU.

## Differences from the paper

- The paper pretrains on the Kaggle data and fine-tunes on its own clinical recordings.
  Here every stage uses the Kaggle data, so Stage B is a second pass on the same data
  with the clip-level loss.
- The paper does not give channel widths, head sizes, the α schedule or epoch counts.
  These are set in `config.py`.
- `DECODER_FREQ_UP_STAGES` (0–3) sets how many decoder stages also rebuild the
  MFCC axis; the output always has one value per 10 ms frame. 3 is the paper's
  symmetric decoder (40 rows, 700.7M FLOPs). 0 rebuilds time only (5 rows,
  261.1M FLOPs), which cost 0.05 event F1 on this data. 1 and 2 are in between.
  A checkpoint only loads with the setting it was trained with.
- The SED head is frame-wise and shared across frames. The paper flattens to a
  500-output FC layer, which would add roughly 10M parameters with this decoder.
- Not yet implemented: mean-teacher semi-supervision on unlabeled recordings (paper
  Sec. II-C4). It only helps once unlabeled or noise-only recordings are available.
