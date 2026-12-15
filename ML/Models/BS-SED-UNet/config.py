"""
Configuration for the BS-SED-UNet bowel-sound event detector.

IMPORTANT: This is an independent re-implementation of the sound-event-
detection (SED) branch described in:
    Zhang, H., Tian, F., et al. "Toward Practical Colorectal Cancer
    Diagnosis: A Bowel-Sound-Based System With Portable Sensor and
    On-Board Lightweight AI Model." IEEE IoT Journal 12(21), 2025.
The CRC head and CRC pseudo-label attention are dropped: this model only
answers "bowel sound / no bowel sound" for every 10 ms frame. The authors'
code is not public; choices the paper leaves open (channel widths, head
sizes, alpha schedule, epochs) are reasonable defaults -- tune them.
"""

import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# Paths -- same dataset and annotation layout as Models/FISC-net.
DATA_ROOT = os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "data")
AUDIO_DIR = DATA_ROOT
FEATURES_DIR = os.path.join(os.path.dirname(__file__), "data")
FEATURES_FILE = os.path.join(FEATURES_DIR, "clips.npz")
RECORDINGS_FILE = os.path.join(FEATURES_DIR, "recordings.csv")
MODEL_DIR = os.path.join(os.path.dirname(__file__), "models")
NORM_STATS_FILE = os.path.join(MODEL_DIR, "norm_stats.npz")

COL_START = "start_time"
COL_END = "end_time"
COL_LABEL = "label"
# a=single burst, b=multiple burst, bc=burst+continuous, d=long digestive,
# m=mechanical-like, s=continuous random sound; o/NaN are non-bowel.
POSITIVE_LABEL_VALUES = {"a", "b", "bc", "d", "m", "s"}
CLASS_NAMES = ["no_bowel_sound", "bowel_sound"]

# ---------------------------------------------------------------------
# Signal preprocessing (paper Sec. II-B)
# ---------------------------------------------------------------------
SAMPLE_RATE = 8000
BANDPASS_LOW_HZ = 80              # literature BS band 80-2000 Hz; the paper used
BANDPASS_HIGH_HZ = 2000           # 10-1000 Hz (80-2000 scored better on this data)
BUTTERWORTH_ORDER = 5

# 5 s clips, 50% overlap; 20 ms Hamming frames with a 10 ms shift, so one
# clip yields 500 frames. Frame t is centred on the 10 ms cell
# [t*10 ms, (t+1)*10 ms), the same timeline FISC-net predicts on.
CLIP_DURATION = 2.0
CLIP_OVERLAP = 0.5
CLIP_LENGTH = int(SAMPLE_RATE * CLIP_DURATION)
CLIP_HOP_LENGTH = int(CLIP_LENGTH * (1 - CLIP_OVERLAP))
WIN_LENGTH = 160                  # 20 ms
HOP_LENGTH = 80                   # 10 ms
N_FRAMES = CLIP_LENGTH // HOP_LENGTH   # 500
FRAME_DURATION = HOP_LENGTH / SAMPLE_RATE

# Features: log-Mel is cached, MFCC = DCT(log-Mel) is taken on the fly so
# FilterAugment can act on the Mel bands first.
N_FFT = 512                       # zero-padded 160-sample frames -> 15.6 Hz bins
N_MELS = 40
N_MFCC = 24
MEL_FMIN = 0
MEL_FMAX = BANDPASS_HIGH_HZ
LOG_EPS = 1e-10

# ---------------------------------------------------------------------
# Model (paper Sec. II-C1): U-Net of BS-Blocks, 3 down / 3 up stages
# ---------------------------------------------------------------------
STEM_CHANNELS = 16
STAGE_CHANNELS = (32, 48, 64)     # encoder depths after each maxpool
BLOCK_SQUEEZE_RATIO = 4           # BS-Block 1x1 compression factor
HEAD_CHANNELS = 4                 # 1x1 conv before the frame-wise FC head
HEAD_HIDDEN = 64
HEAD_DROPOUT = 0.3
# How many decoder stages (deepest first) also upsample the MFCC axis; the
# others upsample time only. Time is always fully restored (one output per
# 10 ms frame); this sets how many MFCC rows the decoder rebuilds:
#   0 -> 5 rows  (261 M FLOPs per 5 s clip, "time-only")
#   1 -> 10 rows
#   2 -> 20 rows
#   3 -> 40 rows (701 M FLOPs, the paper's symmetric U-Net)
# A checkpoint only loads with the setting it was trained with.
DECODER_FREQ_UP_STAGES = 2

# ---------------------------------------------------------------------
# Training (paper Sec. III-B2, adapted to a single labeled dataset)
# ---------------------------------------------------------------------
RANDOM_SEED = 42
VAL_SPLIT = 0.2                   # same recording split as FISC-net, so
TEST_SPLIT = 0.2                  # test results are directly comparable
BATCH_SIZE = 32
USE_POS_WEIGHT = True             # BS frames are the minority class

# Stage A1: supervised SED.
SED_EPOCHS = 60
SED_LR = 1e-3
# Stage A2: SED + masked MFCC reconstruction, encoder frozen.
RECON_EPOCHS = 30
RECON_LR = 1e-4
MASK_RATIO = 0.15                 # paper: >15% hurts
MASK_TOKEN_FRACTION = 0.8         # the rest of the masked frames get noise
# alpha in L = alpha*L_SED + (1-alpha)*L_masked ramps 1.0 -> 0.5.
ALPHA_START = 1.0
ALPHA_END = 0.5
# Stage B: fine-tune with frame + clip-level SED loss, recon head removed.
FINETUNE_EPOCHS = 40
FINETUNE_ENCODER_LR = 1e-5
FINETUNE_LR = 1e-4
CLIP_LOSS_WEIGHT = 0.5
EARLY_STOP_PATIENCE = 10

# Augmentation (paper Sec. II-B3).
MIXUP_PROB = 0.5
MIXUP_ALPHA = 0.2
MAX_TIME_SHIFT_FRAMES = 50        # 0.5 s circular shift
FILTER_AUG_PROB = 0.5
FILTER_AUG_DB_RANGE = (-6.0, 6.0)
FILTER_AUG_BANDS = (2, 5)
GAUSSIAN_NOISE_STD = 0.05         # on z-scored MFCCs

# ---------------------------------------------------------------------
# Inference / post-processing (units are 10 ms frames, as in FISC-net)
# ---------------------------------------------------------------------
# Defaults only: train.py tunes both thresholds on the validation split
# (max F1) and writes them to THRESHOLDS_FILE, which inference/evaluate use.
FRAME_POSITIVE_THRESHOLD = 0.5
THRESHOLDS_FILE = os.path.join(MODEL_DIR, "thresholds.json")
PROB_SMOOTH_KERNEL = 5
MIN_POSITIVE_RUN_FRAMES = 2
MAX_NEGATIVE_GAP_FRAMES = 1
# Recording score = linear-softmax pooling of frame probabilities
# (paper eq. 13): sum(p^2) / sum(p).
RECORDING_POSITIVE_THRESHOLD = 0.5
