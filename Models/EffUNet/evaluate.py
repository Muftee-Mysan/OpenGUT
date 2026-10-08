"""
Evaluates a trained EffUNet on one split, the way the paper does.

Every recording is cut into back-to-back segments, spotted, and compared
with the raw annotations sample by sample (16 kHz), so the scores do not
depend on the 10 ms frame grid:
    sample         precision / recall / F1 pooled over the split, and the
                   median and IQR over recordings that contain bowel sounds
    timing errors  2-class segment errors of Ward et al.: false positives
                   are insertions, overfills or merges; false negatives are
                   deletions, underfills or fragmentations (seconds)

Usage:
    python evaluate.py                     # test split, models_<dataset>/effunet.pt
    python evaluate.py --split val --threshold 0.4
"""

import argparse
import json
import logging
import os

import numpy as np
import torch

import config
import dataset
import features
from model import load_model

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def predict_segments(model, x, device, batch_size=config.BATCH_SIZE):
    """Bowel-sound probability (S, PADDED_FRAMES) for segments x (numpy)."""
    model.eval()
    out = []
    for i in range(0, len(x), batch_size):
        batch = torch.from_numpy(x[i:i + batch_size]).to(device)
        with torch.autocast(device.type, enabled=config.USE_AMP and device.type == "cuda"):
            out.append(model.predict(batch).cpu().numpy())
    return np.concatenate(out)


def predict_split(model, cache, split, device):
    """[(recording row, per-frame probabilities)] for every recording in split."""
    x, _, recs, starts = dataset.split_segments(cache, split)
    probs = predict_segments(model, x, device)
    return [(cache["recordings"].iloc[rec], dataset.stitch(probs[recs == rec], starts[recs == rec],
                                                           int(cache["recordings"].iloc[rec]["n_frames"])))
            for rec in np.unique(recs)]


def timing_errors(truth, pred):
    """Samples of each 2-class segment error type (Ward et al. 2011)."""
    hit = truth & pred
    errors = dict.fromkeys(("insertion", "overfill", "merge", "deletion", "underfill", "fragmentation"), 0)

    def touching_hits(start, end):
        return int(start > 0 and hit[start - 1]) + int(end < len(hit) and hit[end])

    for start, end in features.runs(pred & ~truth):
        errors[("insertion", "overfill", "merge")[touching_hits(start, end)]] += end - start
    for start, end in features.runs(truth & ~pred):
        errors[("deletion", "underfill", "fragmentation")[touching_hits(start, end)]] += end - start
    return errors


def _prf(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def _median_iqr(values):
    q1, median, q3 = np.percentile(values, [25, 50, 75])
    return {"median": float(median), "iqr": float(q3 - q1)}


def evaluate_split(model, cache, split, device, threshold=config.BS_THRESHOLD):
    totals = np.zeros(3)
    per_recording, samples, bs_samples = [], 0, 0
    errors = {}
    for row, probs in predict_split(model, cache, split, device):
        n = int(row["n_samples"])
        events = cache["events"][cache["event_recording"] == row.name]
        truth = features.events_to_sample_mask(events, n)
        pred = features.frames_to_sample_mask(probs >= threshold, n)
        counts = np.array([np.sum(truth & pred), np.sum(pred & ~truth), np.sum(truth & ~pred)])
        totals += counts
        samples += n
        bs_samples += int(truth.sum())
        if truth.any():
            per_recording.append(_prf(*counts))
        for name, value in timing_errors(truth, pred).items():
            errors[name] = errors.get(name, 0) + value

    results = {
        "dataset": config.DATASET,
        "split": split,
        "threshold": threshold,
        "recordings": len(cache["recordings"][cache["recordings"]["split"] == split]),
        "hours": samples / config.SAMPLE_RATE / 3600,
        "bs_ratio": bs_samples / samples,
        "sample": _prf(*totals),
        "per_recording_with_bs": {"recordings": len(per_recording),
                                  **{key: _median_iqr([r[key] for r in per_recording])
                                     for key in ("precision", "recall", "f1") if per_recording}},
        "timing_errors_seconds": {name: value / config.SAMPLE_RATE for name, value in errors.items()},
    }
    log.info("Evaluation on %s split:\n%s", split, json.dumps(results, indent=2))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test", choices=["train", "val", "test"])
    parser.add_argument("--weights", default=config.WEIGHTS_FILE)
    parser.add_argument("--threshold", type=float, default=config.BS_THRESHOLD)
    parser.add_argument("--out", default=None, help="Write metrics JSON here")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, _, _ = load_model(args.weights, device)
    metrics = evaluate_split(model, dataset.load_cache(), args.split, device, args.threshold)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(metrics, f, indent=2)
