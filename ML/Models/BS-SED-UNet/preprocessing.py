"""
Turns the paired <stem>.wav / <stem>.csv recordings into 5 s clips of
log-Mel frames with 10 ms bowel-sound labels, plus a recording-level
train/validation/test split.

The split uses the same recording list, stratification and seed as
Models/FISC-net/train.py, so both models are tested on the same recordings.

Outputs:
    data/clips.npz       logmel (N, 500, 40) float16, labels/weights (N, 500),
                         recording index and start frame of every clip
                         (recordings < 5 s are periodically extended)
    data/recordings.csv  recording, path, n_frames, has_bs, split
    models/norm_stats.npz  per-coefficient MFCC mean/std of training frames

Run directly:
    python preprocessing.py
"""

import glob
import logging
import os

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

import config
import features

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def _resolve_column(df, requested_name, aliases):
    cols_lower = {c.lower(): c for c in df.columns}
    for cand in [requested_name] + aliases:
        if cand in df.columns:
            return cand
        if cand.lower() in cols_lower:
            return cols_lower[cand.lower()]
    raise KeyError(f"No column matching '{requested_name}' in {list(df.columns)}; edit config.COL_*")


def _is_positive(label):
    if pd.isna(label):
        return False
    return str(label).strip().lower() in {str(v).lower() for v in config.POSITIVE_LABEL_VALUES}


def load_recordings():
    """Return [(recording, wav_path, positive_intervals)] for readable pairs."""
    recordings = []
    for wav_path in sorted(glob.glob(os.path.join(config.AUDIO_DIR, "*.wav"))):
        annotation_path = os.path.splitext(wav_path)[0] + ".csv"
        try:
            ann = pd.read_csv(annotation_path)
            if ann.empty:
                recordings.append((os.path.basename(wav_path), wav_path, []))
                continue
            start_col = _resolve_column(ann, config.COL_START, ["start", "onset", "begin", "start_s", "t_start"])
            end_col = _resolve_column(ann, config.COL_END, ["end", "offset", "stop", "end_s", "t_end"])
            label_col = _resolve_column(ann, config.COL_LABEL, ["class", "event", "type", "category"])
        except (OSError, pd.errors.ParserError, KeyError) as exc:
            log.warning("Could not read annotations for '%s': %s", os.path.basename(wav_path), exc)
            continue
        ann = ann.assign(start=pd.to_numeric(ann[start_col], errors="coerce"),
                         end=pd.to_numeric(ann[end_col], errors="coerce")).dropna(subset=["start", "end"])
        ann = ann[ann["end"] > ann["start"]]
        if ann.empty:
            continue
        positive = ann[ann[label_col].apply(_is_positive)]
        recordings.append((os.path.basename(wav_path), wav_path,
                           list(zip(positive["start"].astype(float), positive["end"].astype(float)))))
    log.info("Found %d annotated recordings", len(recordings))
    return recordings


def split_recordings(names, has_bs):
    """Recording-disjoint split identical to FISC-net's train.py."""
    train, test = train_test_split(names, test_size=config.TEST_SPLIT, stratify=has_bs,
                                   random_state=config.RANDOM_SEED)
    label_of = dict(zip(names, has_bs))
    train, val = train_test_split(train, test_size=config.VAL_SPLIT, stratify=[label_of[n] for n in train],
                                  random_state=config.RANDOM_SEED)
    split = {name: "train" for name in train}
    split.update({name: "val" for name in val})
    split.update({name: "test" for name in test})
    return split


def build_feature_dataset():
    os.makedirs(config.FEATURES_DIR, exist_ok=True)
    os.makedirs(config.MODEL_DIR, exist_ok=True)

    rows, logmels, labels, weights, clip_rec, clip_start = [], [], [], [], [], []
    for name, wav_path, intervals in load_recordings():
        try:
            y = features.load_audio(wav_path)
        except Exception as exc:
            log.warning("Could not read '%s': %s -- skipping", wav_path, exc)
            continue
        if len(y) < config.HOP_LENGTH:
            continue
        logmel = features.logmel_frames(y)
        frame_y = features.frame_labels(len(logmel), intervals)
        rec_index = len(rows)
        rows.append({"recording": name, "path": os.path.relpath(wav_path, config.PROJECT_ROOT),
                     "n_frames": len(logmel), "has_bs": int(frame_y.any())})
        # Recordings shorter than a clip are tiled; longer ones are fully
        # covered by clip_starts, so no clip needs silence padding.
        for start in features.clip_starts(len(logmel)):
            end = start + config.N_FRAMES
            logmels.append(features.periodic_extend(logmel[start:end]))
            labels.append(features.periodic_extend(frame_y[start:end]))
            weights.append(np.ones(config.N_FRAMES, dtype=np.uint8))
            clip_rec.append(rec_index)
            clip_start.append(start)

    if not rows:
        raise RuntimeError(f"No usable recordings under {config.AUDIO_DIR}")
    recordings = pd.DataFrame(rows)
    split = split_recordings(recordings["recording"].tolist(), recordings["has_bs"].tolist())
    recordings["split"] = recordings["recording"].map(split)
    recordings.to_csv(config.RECORDINGS_FILE, index=False)

    logmels = np.stack(logmels)
    labels, weights = np.stack(labels), np.stack(weights)
    clip_rec = np.asarray(clip_rec, dtype=np.int32)
    np.savez_compressed(config.FEATURES_FILE, logmel=logmels.astype(np.float16), labels=labels,
                        weights=weights, recording=clip_rec, start_frame=np.asarray(clip_start, np.int32))

    # z-score statistics from real (unpadded) training frames only.
    train_clips = np.isin(clip_rec, np.flatnonzero(recordings["split"].to_numpy() == "train"))
    train_mfcc = features.logmel_to_mfcc(logmels[train_clips])[weights[train_clips].astype(bool)]
    np.savez(config.NORM_STATS_FILE, mean=train_mfcc.mean(axis=0), std=train_mfcc.std(axis=0) + 1e-6)

    for part in ("train", "val", "test"):
        in_part = np.isin(clip_rec, np.flatnonzero(recordings["split"].to_numpy() == part))
        valid = weights[in_part].astype(bool)
        log.info("%-5s recordings=%d clips=%d frames=%d bs_frames=%.2f%%", part,
                 int((recordings["split"] == part).sum()), int(in_part.sum()), int(valid.sum()),
                 100.0 * labels[in_part][valid].mean() if valid.any() else 0.0)
    return recordings


if __name__ == "__main__":
    build_feature_dataset()
