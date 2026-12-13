"""
Settings for training single-pass FISC-Net on features a wearable can
compute live from its microphone (see device_features.py).

The model, training loop and evaluation are FISC-net-SP's, and the
recordings and their train/val/test split are the data-2 ones of
FISC-net-SP-synth, so results here compare directly with that folder's
models_data2_scratch/ (same recordings, the original offline features).
Importing this module puts those folders on the import path and points
FISC-net-SP's clip cache at this folder's data/.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SYNTH_DIR = os.path.abspath(os.path.join(HERE, "..", "FISC-net-SP-synth"))
if SYNTH_DIR not in sys.path:
    sys.path.append(SYNTH_DIR)

import synth_settings  # noqa: E402  (FISC-net-SP-synth; puts FISC-net-SP and BS-SED-UNet on the path)
import settings  # noqa: E402  (FISC-net-SP's settings.py)

DATA2_ROOT = synth_settings.DATA2_ROOT
DATA2_SPLIT = synth_settings.DATA2_SPLIT

# Two clip caches, written by prepare_device.py: log-Mel at the recording's
# own gain, and the same with the running background level subtracted.
CLIPS_FILES = {"raw": os.path.join(HERE, "data", "data2_clips.npz"),
               "floor": os.path.join(HERE, "data", "data2_clips_floor.npz")}
settings.sed.FEATURES_FILE = CLIPS_FILES["raw"]
settings.sed.RECORDINGS_FILE = os.path.join(HERE, "data", "data2_recordings.csv")

# Level normalisation:
#   "floor" subtract the background level, tracked over the last seconds
#           (device_features.subtract_floor): independent of gain
#   "clip"  subtract each 2 s clip's mean log-Mel value: independent of gain
#   "none"  fixed gain: the model sees the microphone's absolute level
NORMS = ("floor", "clip", "none")

# Background level for "floor": this percentile of the frame levels (mean
# log-Mel of a 10 ms frame) over the trailing window, recomputed every
# update period. On the device: a ring buffer of 2000 frame levels.
FLOOR_WINDOW_SEC = 20.0
FLOOR_UPDATE_SEC = 1.0
FLOOR_PERCENTILE = 10.0


def use_model_dir(norm):
    """Point FISC-net-SP's paths at the clip cache for this normalisation
    and at this folder's models_<norm>/ for outputs."""
    settings.sed.FEATURES_FILE = CLIPS_FILES["floor" if norm == "floor" else "raw"]
    settings.MODEL_DIR = os.path.join(HERE, f"models_{norm}")
    settings.KERAS_MODEL = os.path.join(settings.MODEL_DIR, "fiscnet_sp.keras")
    settings.NORM_STATS_FILE = os.path.join(settings.MODEL_DIR, "norm_stats.npz")
    return settings.MODEL_DIR
