"""
Builds the data-2 clip caches with device-style features: the same
recordings, labels, split and file layout as FISC-net-SP-synth's
prepare_data2.py, with device_features.load_logmel in place of
features.load_audio.

Outputs:
    data/data2_clips.npz        logmel (N, 200, 40) float16, labels (N, 200),
                                recording index and start frame of every clip,
                                at the recording's own gain (--norm clip / none)
    data/data2_clips_floor.npz  the same, with the running background level
                                subtracted from each recording (--norm floor)
    data/data2_recordings.csv   recording, path, n_frames, has_bs, split

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_device.py
"""

import logging
import os

import numpy as np
import pandas as pd

import device_settings
import device_features
import settings
from settings import sed
import features                      # BS-SED-UNet/features.py

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def build_clips():
    rows, labels, clip_rec, clip_start = [], [], [], []
    logmels = {"raw": [], "floor": []}
    for name, split in device_settings.DATA2_SPLIT.items():
        wav_path = os.path.join(device_settings.DATA2_ROOT, f"{name}.wav")
        events = pd.read_csv(os.path.join(device_settings.DATA2_ROOT, f"{name}.txt"), sep="\t", header=None,
                             usecols=[0, 1], names=["start", "end"])
        events = events[events["end"] > events["start"]]

        logmel = device_features.load_logmel(wav_path)
        streams = {"raw": logmel, "floor": device_features.subtract_floor(logmel)}
        frame_y = features.frame_labels(len(logmel), list(zip(events["start"], events["end"])))
        rec_index = len(rows)
        rows.append({"recording": name, "path": os.path.relpath(wav_path, sed.PROJECT_ROOT),
                     "n_frames": len(logmel), "has_bs": int(frame_y.any()), "split": split})
        starts = features.clip_starts(len(logmel))
        for start in starts:
            for kind, stream in streams.items():
                logmels[kind].append(stream[start:start + settings.N_FRAMES])
            labels.append(frame_y[start:start + settings.N_FRAMES])
            clip_rec.append(rec_index)
            clip_start.append(start)
        log.info("%-5s %s: %.0f s, %d events, %d clips, bs_frames=%.2f%%, mean log-Mel=%.2f", split, name,
                 len(logmel) * sed.FRAME_DURATION, len(events), len(starts), 100.0 * frame_y.mean(), logmel.mean())

    os.makedirs(os.path.dirname(sed.RECORDINGS_FILE), exist_ok=True)
    pd.DataFrame(rows).to_csv(sed.RECORDINGS_FILE, index=False)
    for kind, path in device_settings.CLIPS_FILES.items():
        np.savez_compressed(path, logmel=np.stack(logmels[kind]).astype(np.float16), labels=np.stack(labels),
                            recording=np.asarray(clip_rec, np.int32), start_frame=np.asarray(clip_start, np.int32))
        log.info("Wrote %s", path)
    log.info("Wrote %s", sed.RECORDINGS_FILE)


if __name__ == "__main__":
    build_clips()
