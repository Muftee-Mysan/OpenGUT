"""
Settings for single-pass FISC-Net (FISC-net-SP).

FISC-Netv1's five Conv(16, 3x3) layers, rearranged so one forward pass
over a whole clip gives one bowel-sound probability per 10 ms frame,
instead of one forward pass per frame (Models/FISC-net) or one label
per clip (the original FISC-Net).

Audio features, clips, frame labels and the train/val/test split all come
from Models/BS-SED-UNet (its config.py, features.py and data/clips.npz),
so results are directly comparable with both existing models. This folder
therefore has no config.py / features.py / inference.py / evaluate.py of
its own: those names import BS-SED-UNet's modules.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SED_DIR = os.path.abspath(os.path.join(HERE, "..", "BS-SED-UNet"))
if SED_DIR not in sys.path:
    sys.path.append(SED_DIR)

import config as sed  # noqa: E402  (BS-SED-UNet's config.py)

MODEL_DIR = os.path.join(HERE, "models")
KERAS_MODEL = os.path.join(MODEL_DIR, "fiscnet_sp.keras")
QAT_KERAS_MODEL = os.path.join(MODEL_DIR, "fiscnet_sp_qat.keras")
TFLITE_MODEL = os.path.join(MODEL_DIR, "fiscnet_sp_qat.tflite")
PTQ_TFLITE_MODEL = os.path.join(MODEL_DIR, "fiscnet_sp_ptq.tflite")
NORM_STATS_FILE = os.path.join(MODEL_DIR, "norm_stats.npz")

# ---------------------------------------------------------------------
# Input: one clip of log-Mel frames, (N_FRAMES, N_MELS, 1). Both follow
# BS-SED-UNet's config.py; rerun its preprocessing.py after changing them.
# ---------------------------------------------------------------------
N_FRAMES = sed.N_FRAMES                # 200 frames = 2 s at a 10 ms hop
N_MELS = sed.N_MELS                    # 40 log-Mel bands (no DCT, no image)

# ---------------------------------------------------------------------
# Model: FISC-Netv1's conv stack, pooled along the Mel axis only
# ---------------------------------------------------------------------
FILTERS = 16
KERNEL_SIZE = (3, 3)
# Dilation of each conv layer along time. Without time pooling, five 3x3
# convs see only 11 frames (110 ms); (1, 2, 4, 8, 16) widens that to 63
# frames (630 ms) at no extra cost. (1, 1, 1, 1, 1) is the plain stack.
TIME_DILATIONS = (1, 2, 4, 8, 16)
HEAD_UNITS = 64                        # FISC-net's dense layer, applied per frame
DROPOUT_RATE = 0.3

# ---------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------
RANDOM_SEED = sed.RANDOM_SEED
BATCH_SIZE = 32
EPOCHS = 150
LEARNING_RATE = 1e-3
EARLY_STOP_PATIENCE = 20               # epochs without a better val PR-AUC
USE_POS_WEIGHT = True                  # BS frames are ~7% of all frames
MAX_TIME_SHIFT_FRAMES = 50             # 0.5 s circular shift
GAUSSIAN_NOISE_STD = 0.05              # on z-scored log-Mel
QAT_EPOCHS = 10
