"""
Turns the recordings of the selected dataset (config.DATASET) into a cache
of log-Mel frames with frame labels, plus a recording-level split.

kaggle: <stem>.wav / <stem>.csv pairs; the split uses the same recording
list, stratification and seed as FISC-net and BS-SED-UNet, so all three
are tested on the same recordings (expect 1027 / 257 / 322).
data2: <stem>.wav / <stem>.txt (Audacity labels); split by session.

Outputs (data/):
    <dataset>_frames.npz      logmel (all frames, 128) float16, labels,
                              offsets of each recording's frames, training
                              mean/std, and the labelled events in seconds
    <dataset>_recordings.csv  recording, path, n_samples, n_frames, has_bs, split

Run directly:
    EFFUNET_DATASET=kaggle python preprocessing.py
"""

import glob
import logging
import math
import os

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

import config
import features

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def kaggle_recordings():
    """[(name, wav_path, bowel-sound intervals)], in BS-SED-UNet's order."""
    positive = {c.lower() for c in config.KAGGLE_POSITIVE_CATEGORIES}
    recordings = []
    for wav_path in sorted(glob.glob(os.path.join(config.DATA_ROOT, "*.wav"))):
        ann = pd.read_csv(os.path.splitext(wav_path)[0] + ".csv")
        ann = ann.assign(start=pd.to_numeric(ann["start"], errors="coerce"),
                         end=pd.to_numeric(ann["end"], errors="coerce")).dropna(subset=["start", "end"])
        ann = ann[ann["end"] > ann["start"]]
        ann = ann[ann["category"].astype(str).str.strip().str.lower().isin(positive)]
        recordings.append((os.path.basename(wav_path), wav_path,
                           list(zip(ann["start"].astype(float), ann["end"].astype(float)))))
    return recordings


def kaggle_split(rows):
    """Recording-disjoint split identical to FISC-net / BS-SED-UNet. Their
    has_bs flag is "an event touches one of the recording's 10 ms cells"."""
    names = [row["recording"] for row in rows]
    has_bs = []
    for row in rows:
        cells = math.ceil(row["n_samples"] / config.SAMPLE_RATE * 100)
        has_bs.append(int(any(max(0, math.floor(s / 0.01)) < min(cells, math.ceil(e / 0.01))
                              for s, e in row["events"])))
    train, test = train_test_split(names, test_size=config.TEST_SPLIT, stratify=has_bs,
                                   random_state=config.RANDOM_SEED)
    label_of = dict(zip(names, has_bs))
    train, val = train_test_split(train, test_size=config.VAL_SPLIT, stratify=[label_of[n] for n in train],
                                  random_state=config.RANDOM_SEED)
    split = {name: "train" for name in train}
    split.update({name: "val" for name in val})
    split.update({name: "test" for name in test})
    return split


def data2_recordings():
    recordings = []
    for name in config.DATA2_SPLIT:
        events = pd.read_csv(os.path.join(config.DATA_ROOT, f"{name}.txt"), sep="\t", header=None,
                             usecols=[0, 1], names=["start", "end"])
        events = events[events["end"] > events["start"]]
        recordings.append((f"{name}.wav", os.path.join(config.DATA_ROOT, f"{name}.wav"),
                           list(zip(events["start"].astype(float), events["end"].astype(float)))))
    return recordings


def build_cache():
    os.makedirs(config.FEATURES_DIR, exist_ok=True)
    recordings = kaggle_recordings() if config.DATASET == "kaggle" else data2_recordings()
    log.info("Dataset '%s': %d recordings under %s", config.DATASET, len(recordings), config.DATA_ROOT)

    rows, logmels, labels = [], [], []
    for name, wav_path, events in recordings:
        y = features.load_audio(wav_path)
        logmel = features.logmel_frames(y)
        frame_y = features.frame_labels(len(logmel), events)
        rows.append({"recording": name, "path": os.path.relpath(wav_path, config.PROJECT_ROOT),
                     "n_samples": len(y), "n_frames": len(logmel), "has_bs": int(frame_y.any()),
                     "events": events})
        logmels.append(logmel)
        labels.append(frame_y)

    if config.DATASET == "kaggle":
        split = kaggle_split(rows)
    else:
        split = {f"{name}.wav": part for name, part in config.DATA2_SPLIT.items()}
    for row in rows:
        row["split"] = split[row["recording"]]

    # One scalar mean/std over all training frames ("spectrograms were standardized").
    train_frames = np.concatenate([m for m, row in zip(logmels, rows) if row["split"] == "train"])
    mean, std = float(train_frames.mean()), float(train_frames.std())

    event_rec = [i for i, row in enumerate(rows) for _ in row["events"]]
    events = np.asarray([e for row in rows for e in row["events"]], dtype=np.float64).reshape(-1, 2)
    offsets = np.concatenate([[0], np.cumsum([len(m) for m in logmels])])
    np.savez_compressed(config.FEATURES_FILE, logmel=np.concatenate(logmels).astype(np.float16),
                        labels=np.concatenate(labels), offsets=offsets, mean=mean, std=std,
                        event_recording=np.asarray(event_rec, dtype=np.int32), events=events)
    table = pd.DataFrame(rows).drop(columns="events")
    table.to_csv(config.RECORDINGS_FILE, index=False)

    for part in ("train", "val", "test"):
        in_part = [i for i, row in enumerate(rows) if row["split"] == part]
        frame_y = np.concatenate([labels[i] for i in in_part]) if in_part else np.zeros(0)
        log.info("%-5s recordings=%d frames=%d (%.1f min) bs_frames=%.2f%%", part, len(in_part), len(frame_y),
                 len(frame_y) * config.FRAME_DURATION / 60, 100.0 * frame_y.mean() if len(frame_y) else 0.0)
    log.info("Segments of %d frames, padded to %d; mean=%.3f std=%.3f; wrote %s", config.N_FRAMES,
             config.PADDED_FRAMES, mean, std, config.FEATURES_FILE)
    return table


if __name__ == "__main__":
    build_cache()
