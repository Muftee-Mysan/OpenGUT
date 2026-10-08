"""
Configuration for the EffUNet bowel-sound spotter.

IMPORTANT: This is an independent re-implementation of:
    Baronetto, A., Graf, L., Fischer, S., Neurath, M. F., Amft, O.
    "Multiscale Bowel Sound Event Spotting in Highly Imbalanced Wearable
    Monitoring Data: Algorithm Development and Validation Study."
    JMIR AI 2024;3:e51118.
The authors' code and data are not public. Values the paper states are
marked "paper"; the rest (decoder widths, dice smoothing, dataset
handling) are choices made here -- see README.md.
"""

import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------
# Dataset. Pick with the EFFUNET_DATASET environment variable:
#   kaggle  1606 two-second recordings (datasets/bowel-sounds/data), same
#           recording split as FISC-net / BS-SED-UNet. One segment each.
#   data2   7 long recordings (datasets/bowel-sounds/bowel-sounds-data-2),
#           cut into the paper's 10 s segments, split by session.
# ---------------------------------------------------------------------
DATASET = os.environ.get("EFFUNET_DATASET", "kaggle")
_DATASETS = {
    "kaggle": {"root": os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "data"),
               "segment_seconds": 2.0},
    "data2": {"root": os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "bowel-sounds-data-2"),
              "segment_seconds": 10.0},           # paper
}
if DATASET not in _DATASETS:
    raise ValueError(f"EFFUNET_DATASET must be one of {sorted(_DATASETS)}, got '{DATASET}'")
DATA_ROOT = _DATASETS[DATASET]["root"]
SEGMENT_SECONDS = _DATASETS[DATASET]["segment_seconds"]

# kaggle: a=single burst, b=multiple burst, bc=burst+continuous, d=long
# digestive, m=mechanical-like, s=continuous random sound; o/NaN are
# non-bowel (same rule as FISC-net / BS-SED-UNet). data2: every labelled
# interval is a bowel sound.
KAGGLE_POSITIVE_CATEGORIES = {"a", "b", "bc", "d", "m", "s"}
# kaggle split: same seed and stratification as FISC-net / BS-SED-UNet.
RANDOM_SEED = 42
VAL_SPLIT = 0.2
TEST_SPLIT = 0.2
# data2 split by session, as in FISC-net-SP-synth/synth_settings.py.
DATA2_SPLIT = {
    "record_100524001_1": "train", "record_100524001_2": "train",
    "record_300424001_1": "train", "record_300424001_2": "train",
    "record_150524003_1": "train",
    "record_080524002_2": "val",
    "record_080524001_1": "test",
}

FEATURES_DIR = os.path.join(HERE, "data")
FEATURES_FILE = os.path.join(FEATURES_DIR, f"{DATASET}_frames.npz")
RECORDINGS_FILE = os.path.join(FEATURES_DIR, f"{DATASET}_recordings.csv")
MODEL_DIR = os.path.join(HERE, f"models_{DATASET}")
WEIGHTS_FILE = os.path.join(MODEL_DIR, "effunet.pt")
# AudioSet-pretrained EfficientNet-B2 from the PSLA repository (see README).
AUDIOSET_WEIGHTS = os.path.join(HERE, "pretrained", "audioset_effnet_b2.pth")

# ---------------------------------------------------------------------
# Audio and features (paper "Audio Preprocessing")
# ---------------------------------------------------------------------
SAMPLE_RATE = 16000               # paper; also AudioSet's rate
HIGHPASS_HZ = 60                  # paper: high-pass biquad
WIN_LENGTH = 400                  # paper: 25 ms Hanning window
HOP_LENGTH = 160                  # paper: 10 ms stride
N_FFT = 512
N_MELS = 128                      # paper
MEL_FMIN = 20                     # Kaldi fbank defaults, as in PSLA
MEL_FMAX = SAMPLE_RATE / 2
PREEMPHASIS = 0.97
FRAME_DURATION = HOP_LENGTH / SAMPLE_RATE

SEGMENT_SAMPLES = int(SEGMENT_SECONDS * SAMPLE_RATE)
# Frames wholly inside one segment: 998 for 10 s (paper), 198 for 2 s.
N_FRAMES = 1 + (SEGMENT_SAMPLES - WIN_LENGTH) // HOP_LENGTH
# Zero-padded length fed to the network. The encoder halves time 5 times,
# so it must divide by 32; the paper pads 998 -> 1056, i.e. to the second
# multiple of 32 above N_FRAMES, which this reproduces (198 -> 256).
PADDED_FRAMES = 32 * (N_FRAMES // 32 + 2)
# Frames between the starts of consecutive segments. Evaluation always uses
# back-to-back segments (paper). Training may overlap them: the paper had
# 136 h and did not need to, data2 has about 1 h of training audio.
SEGMENT_HOP_FRAMES = SEGMENT_SAMPLES // HOP_LENGTH
TRAIN_SEGMENT_HOP_FRAMES = SEGMENT_HOP_FRAMES // 2

# A frame is bowel sound if events cover >= 50% of it (paper eq. 4). Events
# shorter than a frame would then never be labelled, so for those the
# frame only has to contain >= 50% of the event.
LABEL_OVERLAP = 0.5

# ---------------------------------------------------------------------
# Model (paper "Efficient-U-Net Model", Fig. 1)
# ---------------------------------------------------------------------
ENCODER_NAME = "efficientnet-b2"
# Channels of the encoder outputs used as skips (1/2, 1/4, 1/8, 1/16 of the
# input) and of its final 1/32 feature map, for EfficientNet-B2.
ENCODER_SKIP_CHANNELS = (16, 24, 48, 120)
ENCODER_FEATURE_CHANNELS = 1408
# Output channels of the five up-conv blocks, deepest first. Not given in
# the paper; these bring the model to roughly its reported 18.1 M parameters.
DECODER_CHANNELS = (512, 256, 128, 64, 32)

# ---------------------------------------------------------------------
# Training (paper "Training and Data Augmentation")
# ---------------------------------------------------------------------
EPOCHS = 25
BATCH_SIZE = 32
LEARNING_RATE = 1e-4
LR_DECAY = 0.85                   # per epoch ...
LR_DECAY_START_EPOCH = 6          # ... from this epoch on (1-based)
ADAM_BETAS = (0.95, 0.999)
WEIGHT_DECAY = 5e-7
DICE_EPS = 1e-6
USE_AMP = True                    # mixed precision; not in the paper, saves GPU memory

MAX_FREQ_MASK_BINS = 24
MAX_TIME_MASK_FRACTION = 0.10
MAX_TIME_SHIFT_FRAMES = 10
MAX_NOISE_MAGNITUDE = 0.1

# ---------------------------------------------------------------------
# Spotting
# ---------------------------------------------------------------------
# Softmax arg-max over {non-BS, BS} is a 0.5 threshold on the BS probability.
BS_THRESHOLD = 0.5
