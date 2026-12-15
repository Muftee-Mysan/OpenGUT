"""
Loads the frame cache written by preprocessing.py and cuts recordings into
the fixed-length, zero-padded segments the network sees.
"""

import os

import numpy as np
import pandas as pd

import config


def load_cache():
    for path in (config.FEATURES_FILE, config.RECORDINGS_FILE):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{path} not found. Run preprocessing.py first "
                                    f"(EFFUNET_DATASET={config.DATASET}).")
    with np.load(config.FEATURES_FILE) as data:
        cache = {key: data[key] for key in data.files}
    cache["mean"], cache["std"] = float(cache["mean"]), float(cache["std"])
    cache["recordings"] = pd.read_csv(config.RECORDINGS_FILE)
    return cache


def cut_segments(logmel, mean, std, labels=None, hop=config.SEGMENT_HOP_FRAMES):
    """Cut one recording's (n_frames, N_MELS) log-Mel into segments.

    Returns x (S, PADDED_FRAMES, N_MELS) standardized, y (S, PADDED_FRAMES)
    and each segment's start frame. Padding (and a short last segment) is
    zero, i.e. the mean after standardization, and labelled non-BS as in
    the paper.
    """
    # With overlapping segments, skip a trailing start whose frames the
    # previous segment already covers in full.
    starts = [s for s in range(0, max(len(logmel), 1), hop) if s == 0 or len(logmel) - s > config.N_FRAMES - hop]
    x = np.zeros((len(starts), config.PADDED_FRAMES, config.N_MELS), dtype=np.float32)
    y = np.zeros((len(starts), config.PADDED_FRAMES), dtype=np.int64)
    for i, start in enumerate(starts):
        part = logmel[start:start + config.N_FRAMES].astype(np.float32)
        x[i, :len(part)] = (part - mean) / std
        if labels is not None:
            y[i, :len(part)] = labels[start:start + config.N_FRAMES]
    return x, y, np.asarray(starts)


def split_segments(cache, split, hop=config.SEGMENT_HOP_FRAMES):
    """All segments of a split: x, y, recording index and start frame of each."""
    xs, ys, recs, starts = [], [], [], []
    for rec in np.flatnonzero(cache["recordings"]["split"].to_numpy() == split):
        lo, hi = cache["offsets"][rec], cache["offsets"][rec + 1]
        x, y, start = cut_segments(cache["logmel"][lo:hi], cache["mean"], cache["std"], cache["labels"][lo:hi], hop)
        xs.append(x)
        ys.append(y)
        recs.append(np.full(len(start), rec))
        starts.append(start)
    if not xs:
        raise ValueError(f"No recordings in split '{split}'")
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(recs), np.concatenate(starts)


def stitch(segment_probs, starts, n_frames):
    """Per-frame probabilities of a recording from its segments' outputs;
    frames seen by several (overlapping) segments are averaged."""
    total = np.zeros(n_frames, dtype=np.float64)
    count = np.zeros(n_frames, dtype=np.float64)
    for start, probs in zip(starts, segment_probs):
        length = min(config.N_FRAMES, n_frames - start)
        total[start:start + length] += probs[:length]
        count[start:start + length] += 1
    return (total / np.maximum(count, 1)).astype(np.float32)
