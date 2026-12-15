"""
Turns the synthetic dataset (bs_synth_v1) into the clip format FISC-net-SP
trains on: 2 s of log-Mel frames with one bowel-sound label per 10 ms.

Each window goes through BS-SED-UNet's features.py exactly as a real
recording does (resample to 8 kHz, peak-normalise, band-pass, log-Mel), so
the features match the real-data pipeline. Every event
category (SB, MB, CRS, HS) counts as bowel sound. The train/val/test split
is the one in the dataset's clips.csv.

Output:
    data/synth_clips.npz   logmel (N, 200, 40) float16, labels (N, 200),
                           split and name of every clip

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_synth.py
    ../FISC-net/fisc-net/bin/python prepare_synth.py --synth path/to/other_dataset
"""

import argparse
import logging
import os

import numpy as np
import pandas as pd

import synth_settings
import settings
import features                      # BS-SED-UNet/features.py

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def build_synth_clips(synth_root=synth_settings.SYNTH_ROOT):
    clips = pd.read_csv(os.path.join(synth_root, "clips.csv"))
    events = pd.read_csv(os.path.join(synth_root, "events.csv"))
    intervals = {name: list(zip(rows["start"], rows["end"])) for name, rows in events.groupby("file")}

    logmels, labels = [], []
    for name in clips["file"]:
        logmel = features.logmel_frames(features.load_audio(os.path.join(synth_root, "audio", f"{name}.wav")))
        frame_y = features.frame_labels(len(logmel), intervals.get(name, []))
        logmels.append(features.periodic_extend(logmel[:settings.N_FRAMES]))
        labels.append(features.periodic_extend(frame_y[:settings.N_FRAMES]))
    logmels, labels = np.stack(logmels), np.stack(labels)

    os.makedirs(os.path.dirname(synth_settings.SYNTH_CLIPS_FILE), exist_ok=True)
    np.savez_compressed(synth_settings.SYNTH_CLIPS_FILE, logmel=logmels.astype(np.float16), labels=labels,
                        split=clips["split"].to_numpy(dtype=str), name=clips["file"].to_numpy(dtype=str))

    for part in ("train", "val", "test"):
        in_part = (clips["split"] == part).to_numpy()
        log.info("%-5s clips=%d bs_frames=%.2f%% empty_clips=%d", part, int(in_part.sum()),
                 100.0 * labels[in_part].mean(), int((~labels[in_part].any(axis=1)).sum()))
    log.info("Wrote %s", synth_settings.SYNTH_CLIPS_FILE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--synth", default=synth_settings.SYNTH_ROOT, help="Folder written by build_dataset.py")
    args = parser.parse_args()
    build_synth_clips(args.synth)
