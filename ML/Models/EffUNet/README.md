# EffUNet

Bowel-sound (BS) event spotting with one prediction per 10 ms frame. This is an
independent PyTorch re-implementation of:

> Baronetto, Graf, Fischer, Neurath, Amft. "Multiscale Bowel Sound Event Spotting in
> Highly Imbalanced Wearable Monitoring Data: Algorithm Development and Validation
> Study." *JMIR AI* 2024;3:e51118.

The authors' code and their 136 h GastroDigitalShirt dataset are not public, so the
model is trained on this repository's datasets instead.

## Pipeline

| Step | What happens |
|---|---|
| Signal | Resample to 16 kHz, 60 Hz high-pass biquad |
| Features | 25 ms Hanning frames every 10 ms → 128 log-Mel bands (Kaldi-style filterbank, as in the encoder's AudioSet pretraining) → standardized with the training mean/std |
| Segments | Back-to-back segments, zero-padded in time: 10 s = 998 frames → 1056 (paper), 2 s = 198 frames → 256 |
| Labels | A frame is BS if events cover ≥ 50% of it |
| Model | EfficientNet-B2 encoder, five up-conv blocks with skip connections back to the input resolution, 1×1 conv to two classes, average over frequency, softmax per frame |
| Initialisation | Encoder from AudioSet (PSLA), decoder He |
| Training | 25 epochs, batch 32, Adam (lr 1e-4, β 0.95/0.999, weight decay 5e-7), lr ×0.85 per epoch from epoch 6, cross-entropy + dice loss, last-epoch weights |
| Augmentation | Frequency masking (≤ 24 bins), time masking (≤ 10%), ±10 frame shift, white noise in [0, 0.1) |
| Evaluation | Sample-by-sample against the raw annotations: precision / recall / F1 and the six timing errors (insertion, deletion, merge, fragmentation, overfill, underfill) |

## Datasets

Select with the `EFFUNET_DATASET` environment variable. Each has its own cache
(`data/<dataset>_*`) and output folder (`models_<dataset>/`).

| Name | Data | Segments | Split |
|---|---|---|---|
| `kaggle` (default) | `datasets/bowel-sounds/data`, 1606 recordings of 2 s | one 2 s segment per recording | same recordings as FISC-net and BS-SED-UNet (1027 / 257 / 322) |
| `data2` | `datasets/bowel-sounds/bowel-sounds-data-2`, 7 recordings, 91 min | 10 s, as in the paper | by session, as in FISC-net-SP-synth |

## Setup

```bash
pip install efficientnet_pytorch
```

The paper initialises the encoder with the AudioSet-pretrained EfficientNet-B2 of PSLA
(Gong et al. 2021). Download one of the AudioSet checkpoints listed under "Pretrained
Models" in https://github.com/YuanGongND/psla and save it as
`pretrained/audioset_effnet_b2.pth`. Only its `effnet.*` weights are used. Without it,
train with `--encoder-init imagenet` or `--encoder-init none`.

## Usage

```bash
python model.py                          # parameter count and output shape
python preprocessing.py                  # writes data/kaggle_frames.npz and data/kaggle_recordings.csv
python train.py                          # writes models_kaggle/effunet.pt, history.json, test_metrics.json
python evaluate.py --split test          # sample-wise metrics and timing errors
python inference.py rec.wav              # events CSV

EFFUNET_DATASET=data2 python preprocessing.py   # same steps on the long recordings
EFFUNET_DATASET=data2 python train.py --batch-size 16
```

A 10 s segment is 1056 × 128 at full resolution in the last decoder block, so `data2`
needs several GB of GPU memory per batch of 32. Training uses mixed precision
(`config.USE_AMP`); lower `--batch-size` if it does not fit.

## Differences from the paper

- **Data.** The paper trains on 136 h from 27 participants. `kaggle` has 53 min of
  2 s clips, so the network sees 2 s of context instead of 10 s. `data2` keeps the
  10 s segments but has about an hour of training audio.
- **Validation.** The paper uses leave-one-participant-out cross-validation. Here a
  fixed train / val / test split is used so results line up with the other models in
  this repository. The val split is only logged, never used for model selection.
- **Decoder widths** are not given in the paper. `config.DECODER_CHANNELS`
  (512, 256, 128, 64, 32) on the encoder's 1408-channel output should land near the
  reported 18.1 M parameters; `python model.py` prints the actual count.
- **Short events.** With the 50% rule alone, events shorter than 12.5 ms never get a
  positive frame. Half of the `kaggle` events are under 26 ms, so for events shorter
  than a frame the frame only has to contain ≥ 50% of the event.
- **Frame → time.** A positive frame is mapped to the 10 ms cell at the centre of its
  25 ms window, not to the whole window, which would overfill every event by 7.5 ms
  on each side.
- **Dice loss** is computed over the batch, not per segment, and as `1 − dice`
  (equation 5 of the paper adds the dice coefficient itself).
- **Training segments** of `data2` overlap by 50% (`config.TRAIN_SEGMENT_HOP_FRAMES`);
  evaluation segments never overlap.
- **Mixed precision** is used to fit the GPU.
- Not implemented: the analyses over SNR, event duration and BS ratio (paper Fig. 3),
  and the Wang et al. CNN baseline.
