"""
Turns the real recordings of datasets/bowel-sounds/bowel-sounds-data-2
into the clip cache FISC-net-SP trains on, in the layout of BS-SED-UNet's
data/clips.npz and data/recordings.csv.

Each recording goes through BS-SED-UNet's features.py as predict.py does
(resample to 8 kHz, peak-normalise the whole recording, band-pass,
log-Mel) and is cut into 2 s clips with 50% overlap. Every labelled
interval counts as bowel sound, whatever its label. The split is by
session, from synth_settings.DATA2_SPLIT.

Outputs:
    data/data2_clips.npz       logmel (N, 200, 40) float16, labels (N, 200),
                               recording index and start frame of every clip
    data/data2_recordings.csv  recording, path, n_frames, has_bs, split

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_data2.py
"""

import logging
import os

import numpy as np
import pandas as pd

import synth_settings
import settings
from settings import sed
import features                      # BS-SED-UNet/features.py

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def build_data2_clips():
    rows, logmels, labels, clip_rec, clip_start = [], [], [], [], []
    for name, split in synth_settings.DATA2_SPLIT.items():
        wav_path = os.path.join(synth_settings.DATA2_ROOT, f"{name}.wav")
        events = pd.read_csv(os.path.join(synth_settings.DATA2_ROOT, f"{name}.txt"), sep="\t", header=None,
                             usecols=[0, 1], names=["start", "end"])
        events = events[events["end"] > events["start"]]

        logmel = features.logmel_frames(features.load_audio(wav_path))
        frame_y = features.frame_labels(len(logmel), list(zip(events["start"], events["end"])))
        rec_index = len(rows)
        rows.append({"recording": name, "path": os.path.relpath(wav_path, sed.PROJECT_ROOT),
                     "n_frames": len(logmel), "has_bs": int(frame_y.any()), "split": split})
        starts = features.clip_starts(len(logmel))
        for start in starts:
            logmels.append(logmel[start:start + settings.N_FRAMES])
            labels.append(frame_y[start:start + settings.N_FRAMES])
            clip_rec.append(rec_index)
            clip_start.append(start)
        log.info("%-5s %s: %.0f s, %d events, %d clips, bs_frames=%.2f%%", split, name,
                 len(logmel) * sed.FRAME_DURATION, len(events), len(starts), 100.0 * frame_y.mean())

    os.makedirs(os.path.dirname(synth_settings.DATA2_CLIPS_FILE), exist_ok=True)
    pd.DataFrame(rows).to_csv(synth_settings.DATA2_RECORDINGS_FILE, index=False)
    np.savez_compressed(synth_settings.DATA2_CLIPS_FILE, logmel=np.stack(logmels).astype(np.float16),
                        labels=np.stack(labels), recording=np.asarray(clip_rec, np.int32),
                        start_frame=np.asarray(clip_start, np.int32))
    log.info("Wrote %s and %s", synth_settings.DATA2_CLIPS_FILE, synth_settings.DATA2_RECORDINGS_FILE)


if __name__ == "__main__":
    build_data2_clips()
