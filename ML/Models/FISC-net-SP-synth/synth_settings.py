"""
Settings for training single-pass FISC-Net on synthetic bowel sounds.

The model, training loop, features and evaluation are all FISC-net-SP's
(and, through it, BS-SED-UNet's); this folder only swaps the real
clips for the synthetic ones of Bowel_Sound_Generation/Model_1. Importing
this module puts both folders on the import path, so "settings",
"scoring", "model" and "train" below mean FISC-net-SP's files and
"features" / "evaluate" mean BS-SED-UNet's.

It also points FISC-net-SP's output paths at this folder's models/ (or
another folder here, see use_model_dir), in the same layout, so nothing in
FISC-net-SP/models is overwritten.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SP_DIR = os.path.abspath(os.path.join(HERE, "..", "FISC-net-SP"))
if SP_DIR not in sys.path:
    sys.path.append(SP_DIR)

import settings  # noqa: E402  (FISC-net-SP's settings.py)

# Synthetic dataset written by Bowel_Sound_Generation/Model_1/build_dataset.py.
SYNTH_ROOT = os.path.join(settings.sed.PROJECT_ROOT, "Bowel_Sound_Generation", "Model_1", "bs_synth_v1")
SYNTH_CLIPS_FILE = os.path.join(HERE, "data", "synth_clips.npz")

# Real recordings of datasets/bowel-sounds/bowel-sounds-data-2: long .wav
# files with Audacity-style .txt labels (start, end, SB / MB / CRS / HS).
DATA2_ROOT = os.path.join(settings.sed.PROJECT_ROOT, "datasets", "bowel-sounds", "bowel-sounds-data-2")
DATA2_CLIPS_FILE = os.path.join(HERE, "data", "data2_clips.npz")
DATA2_RECORDINGS_FILE = os.path.join(HERE, "data", "data2_recordings.csv")
# Split by session: _1 / _2 of one session stay together. Training has the
# sparse (100524001, 300424001) and the dense (150524003) sessions, so it
# covers every event type.
DATA2_SPLIT = {
    "record_100524001_1": "train", "record_100524001_2": "train",
    "record_300424001_1": "train", "record_300424001_2": "train",
    "record_150524003_1": "train",
    "record_080524002_2": "val",
    "record_080524001_1": "test",
}


def use_model_dir(name):
    """Point FISC-net-SP's output paths at this folder's <name>/."""
    settings.MODEL_DIR = os.path.join(HERE, name)
    settings.KERAS_MODEL = os.path.join(settings.MODEL_DIR, "fiscnet_sp.keras")
    settings.NORM_STATS_FILE = os.path.join(settings.MODEL_DIR, "norm_stats.npz")


def use_data2():
    """Make FISC-net-SP's train.py and scoring.py read the data-2 clips
    instead of BS-SED-UNet's data/clips.npz (same file layout)."""
    settings.sed.FEATURES_FILE = DATA2_CLIPS_FILE
    settings.sed.RECORDINGS_FILE = DATA2_RECORDINGS_FILE


use_model_dir("models")
