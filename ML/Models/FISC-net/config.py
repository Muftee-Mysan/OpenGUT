"""
Configuration for the FISC-Net bowel-sound classifier.

IMPORTANT: This is an independent re-implementation of the architecture
described in:
    Mutlu, E., Serbes, G. "FISC-Net: Classification of Auscultation
    Sounds on an Edge Device." IMSA 2023.
    Mutlu, E., Huseyin, V., Serbes, G. "Bridging Auscultation and Tiny
    Machine Learning..." (FISC-Netv1 follow-up).
The authors' original code is not public, so every implementation
choice not explicitly stated in the paper (e.g. exact n_fft, dense
layer sizes, augmentation details) is a reasonable default -- tune it
to your data.

Edit COL_* and POSITIVE_LABEL_VALUES to match your Kaggle CSV.
"""

import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# Paths
DATA_ROOT = os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "data")
# The dataset stores each recording and annotation beside each other:
# <stem>.wav and <stem>.csv. There is no combined metadata file.
AUDIO_DIR = DATA_ROOT
METADATA_CSV = None
FEATURES_DIR = os.path.join(os.path.dirname(__file__), "data", "features")
# Feature PNGs are derived artifacts. Rebuilding removes old PNGs first so a
# changed label policy cannot silently mix old and new examples.
CLEAR_FEATURES_BEFORE_BUILD = True
MODEL_DIR = os.path.join(os.path.dirname(__file__), "models")

# ---------------------------------------------------------------------
# CSV schema -- EDIT THESE to match your Kaggle metadata file's actual
# column names. Common variants are handled automatically in
# preprocessing.py (case-insensitive match + a few aliases), but if
# your CSV uses something unusual, set it explicitly here.
# ---------------------------------------------------------------------
COL_FILENAME = "filename"      # which .wav file this row refers to
COL_START = "start_time"       # segment start, in seconds
COL_END = "end_time"           # segment end, in seconds
COL_LABEL = "label"            # class label text/int for the segment

# Dataset category mapping (documented in datasets/bowel-sounds/EDA.ipynb):
# a=single burst, b=multiple burst, bc=burst+continuous,
# d=long digestive, m=mechanical-like, s=continuous random sound.
# o="other acoustic event" and missing/NaN categories are non-bowel.
POSITIVE_LABEL_VALUES = {"a", "b", "bc", "d", "m", "s"}

CLASS_NAMES = ["no_bowel_sound", "bowel_sound"]  # index 0 / index 1

# ---------------------------------------------------------------------
# Audio / frame windowing
# ---------------------------------------------------------------------
SAMPLE_RATE = 8000                       # Hz; bowel sounds live in ~100-200 Hz
# Every recording is split into these fixed frames. A frame is positive when
# it overlaps any positively annotated event. Positive frames additionally
# receive a half-hop (50% overlap) copy; negative frames do not.
FRAME_DURATION = 0.010                    # labels/predictions are 10 ms
FRAME_LENGTH = int(SAMPLE_RATE * FRAME_DURATION)
# Each 10 ms prediction receives 41 frames (410 ms) of centered audio context,
# matching the earlier Ficek pipeline's CONTEXT_RADIUS=20.
CONTEXT_DURATION = 0.410
CONTEXT_LENGTH = int(SAMPLE_RATE * CONTEXT_DURATION)
POSITIVE_FRAME_OVERLAP = 0.50
FRAME_HOP_LENGTH = FRAME_LENGTH            # no overlap for non-bowel frames
POSITIVE_FRAME_HOP_LENGTH = int(FRAME_LENGTH * (1 - POSITIVE_FRAME_OVERLAP))
FRAME_MANIFEST = os.path.join(FEATURES_DIR, "frames.csv")

# Temporal post-processing / recording aggregation (units are 10 ms frames).
# These mirror the earlier Ficek pipeline: smooth scores, remove isolated
# positive runs, then aggregate a recording from its strongest frames.
PROB_SMOOTH_KERNEL = 5
MIN_POSITIVE_RUN_FRAMES = 2
MAX_NEGATIVE_GAP_FRAMES = 1
RECORDING_AGGREGATION = "topk"            # max | mean | topk
RECORDING_TOP_K = 5
RECORDING_POSITIVE_THRESHOLD = 0.50
# At inference labels are unknown, therefore all frames use FRAME_HOP_LENGTH.
# A recording is positive when at least one frame crosses this threshold.
FRAME_POSITIVE_THRESHOLD = 0.5

# ---------------------------------------------------------------------
# Mel-spectrogram feature extraction
# ---------------------------------------------------------------------
# Preserve the exact feature settings used to generate the current contextual
# training set and model. Changing these requires rebuilding features/retraining.
N_MELS = 32
N_FFT = 64
HOP_LENGTH = 16
WINDOW = ("tukey", 0.5)
IMG_SIZE = (128, 128)

# ---------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------
BATCH_SIZE = 8
EPOCHS = 60
LEARNING_RATE = 1e-3
VAL_SPLIT = 0.2          # taken out of the training portion
TEST_SPLIT = 0.2         # paper used an 80/20 train/test split
RANDOM_SEED = 42
NUM_CLASSES = 2
USE_CLASS_WEIGHTS = True                  # compensates for many more non-BS frames

# ---------------------------------------------------------------------
# Bowel-sound band-pass filter (post-classification signal cleanup,
# applied at inference time to clips predicted as "bowel_sound")
# ---------------------------------------------------------------------
BANDPASS_LOW_HZ = 20
BANDPASS_HIGH_HZ = 150
BUTTERWORTH_ORDER = 6
