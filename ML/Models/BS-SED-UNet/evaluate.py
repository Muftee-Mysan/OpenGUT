"""
Recording-level evaluation of a trained BS-SED-UNet on one split.

Every recording is stitched back together from its cached clips and run
through the same path as inference.py, then scored at three levels:
    frame      10 ms frames, raw (tuned threshold) and after post-processing
    event      positive runs; a predicted event is a hit if it overlaps a
               labeled event, and a labeled event is found if any predicted
               event overlaps it (any-overlap event F1)
    recording  "contains bowel sound" vs recordings.csv has_bs

Usage:
    python evaluate.py                    # test split, models/bs_sed_unet_final.pt
    python evaluate.py --tune             # re-tune post-processing on val first (~1-2 min)
    python evaluate.py --tune --objective event
    python evaluate.py --split val --onnx models/bs_sed_unet.onnx
"""

import argparse
import json
import logging
import os

import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score)

import config
import features
import inference

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def load_split_recordings(split):
    """Yield (name, logmel, frame_labels, has_bs) rebuilt from data/clips.npz."""
    recordings = pd.read_csv(config.RECORDINGS_FILE)
    with np.load(config.FEATURES_FILE) as data:
        logmel, labels = data["logmel"], data["labels"]
        clip_rec, clip_start = data["recording"], data["start_frame"]
    for index, row in recordings[recordings["split"] == split].iterrows():
        n = int(row["n_frames"])
        rec_logmel = np.zeros((n, config.N_MELS), dtype=np.float32)
        rec_labels = np.zeros(n, dtype=np.uint8)
        for clip in np.flatnonzero(clip_rec == index):
            start = int(clip_start[clip])
            length = min(config.N_FRAMES, n - start)
            rec_logmel[start:start + length] = logmel[clip, :length]
            rec_labels[start:start + length] = labels[clip, :length]
        yield row["recording"], rec_logmel, rec_labels, int(row["has_bs"])


def _binary_metrics(y_true, y_pred):
    return {"accuracy": accuracy_score(y_true, y_pred),
            "precision": precision_score(y_true, y_pred, zero_division=0),
            "recall": recall_score(y_true, y_pred, zero_division=0),
            "f1": f1_score(y_true, y_pred, zero_division=0)}


def _overlaps(event, others):
    return any(event[0] < other[1] and event[1] > other[0] for other in others)


def predict_split(predict, split, stats):
    """[(raw_frame_probs, frame_labels, has_bs)] for every recording in split."""
    return [(inference.predict_frames(predict, logmel, stats), labels, has_bs)
            for _, logmel, labels, has_bs in load_split_recordings(split)]


def _f1(y_true, y_pred):
    tp = np.sum(y_true & y_pred)
    denom = 2 * tp + np.sum(~y_true & y_pred) + np.sum(y_true & ~y_pred)
    return 2 * tp / denom if denom else 0.0


def event_counts(labels, post):
    """(predicted events hitting a label, predicted events, labeled events found, labeled events)."""
    gt_events = inference.events_from_labels(labels)
    pred_events = inference.events_from_labels(post)
    return (sum(_overlaps(e, gt_events) for e in pred_events), len(pred_events),
            sum(_overlaps(e, pred_events) for e in gt_events), len(gt_events))


def _event_f1(counts):
    hits, predicted, found, labeled = np.sum(counts, axis=0)
    p = hits / predicted if predicted else 0.0
    r = found / labeled if labeled else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


# Search space for tune_thresholds. "low" offsets are subtracted from the
# high threshold for hysteresis; None means a single plain threshold.
TUNE_HIGH = np.round(np.arange(0.30, 0.96, 0.05), 2)
TUNE_LOW_OFFSETS = (None, 0.1, 0.2, 0.3, 0.4)
TUNE_KERNELS = (1, 3, 5)
TUNE_MIN_RUNS = (1, 2, 3)
TUNE_MAX_GAPS = (0, 1, 2)


def tune_thresholds(predict, stats=None, split="val", objective="mean"):
    """Grid-search post-processing for a model on the validation split."""
    stats = stats or features.load_norm_stats()
    return tune_on_predictions(predict_split(predict, split, stats), objective, split)


def tune_on_predictions(predictions, objective="mean", split="val"):
    """Grid-search post-processing on precomputed [(raw, labels, has_bs)].

    Frame stage: high threshold, optional hysteresis low threshold, median
    kernel, minimum run and gap bridging, maximising `objective`: "frame"
    (frame F1), "event" (event F1) or "mean" of the two. Event F1 alone can
    be gamed by merging everything into a few long events, so "mean" is the
    default. Recording stage: the recording threshold maximising recording F1.
    """
    y_true = np.concatenate([labels for _, labels, _ in predictions]).astype(bool)

    best, best_score = None, -1.0
    for kernel in TUNE_KERNELS:
        smoothed = [inference.smooth_scores(raw, kernel) for raw, _, _ in predictions]
        for high in TUNE_HIGH:
            for offset in TUNE_LOW_OFFSETS:
                low = None if offset is None else round(float(high - offset), 2)
                if low is not None and low < 0.05:
                    continue
                binary = [inference.binarize(scores, high, low) for scores in smoothed]
                for min_run in TUNE_MIN_RUNS:
                    for max_gap in TUNE_MAX_GAPS:
                        post = [inference._smooth_binary_runs(b, min_run, max_gap) for b in binary]
                        frame_f1 = _f1(y_true, np.concatenate(post).astype(bool))
                        event_f1 = _event_f1([event_counts(labels, p)
                                              for (_, labels, _), p in zip(predictions, post)])
                        score = {"frame": frame_f1, "event": event_f1,
                                 "mean": (frame_f1 + event_f1) / 2}[objective]
                        if score > best_score:
                            best_score = score
                            best = {"frame": float(high), "low": low, "kernel": kernel,
                                    "min_run": min_run, "max_gap": max_gap,
                                    "val_frame_f1": float(frame_f1), "val_event_f1": float(event_f1)}

    post = [inference.postprocess(raw, best) for raw, _, _ in predictions]
    rec_true = [has_bs for _, _, has_bs in predictions]
    rec_scores = np.array([inference.recording_score(scores) for scores, _ in post])
    has_frame = np.array([labels.any() for _, labels in post])
    grid = np.round(np.arange(0.05, 0.96, 0.025), 3)
    rec_f1 = {t: f1_score(rec_true, (rec_scores >= t) & has_frame, zero_division=0) for t in grid}
    best["recording"] = float(max(rec_f1, key=rec_f1.get))
    best["val_recording_f1"] = float(rec_f1[best["recording"]])
    best["objective"] = objective
    log.info("Tuned post-processing on %s: %s", split, best)
    return best


def evaluate_split(predict, split="test", stats=None, thresholds=None):
    stats = stats or features.load_norm_stats()
    return evaluate_predictions(predict_split(predict, split, stats), thresholds, split)


def evaluate_predictions(predictions, thresholds=None, split="test", verbose=True):
    """Frame, event and recording metrics for precomputed [(raw, labels, has_bs)]."""
    thresholds = thresholds or inference.load_thresholds()
    y_true, raw_scores, post_labels, counts = [], [], [], []
    rec_true, rec_pred = [], []
    for raw, labels, has_bs in predictions:
        scores, post = inference.postprocess(raw, thresholds)
        y_true.append(labels)
        raw_scores.append(raw)
        post_labels.append(post)
        counts.append(event_counts(labels, post))

        label, _, _ = inference.recording_prediction(scores, post, thresholds["recording"])
        rec_true.append(has_bs)
        rec_pred.append(int(label == "bowel_sound"))

    if not y_true:
        raise ValueError(f"No recordings in split '{split}'")
    y_true = np.concatenate(y_true)
    raw_scores = np.concatenate(raw_scores)
    post_labels = np.concatenate(post_labels)

    pred_hits, pred_total, gt_found, gt_total = (int(v) for v in np.sum(counts, axis=0))
    event_p = pred_hits / pred_total if pred_total else 0.0
    event_r = gt_found / gt_total if gt_total else 0.0
    results = {
        "split": split,
        "postprocessing": {k: thresholds[k] for k in ("frame", "low", "kernel", "min_run", "max_gap", "recording")},
        "recordings": len(rec_true),
        "frames": int(len(y_true)),
        "bs_frame_fraction": float(y_true.mean()),
        "frame_raw": _binary_metrics(y_true, raw_scores >= thresholds["frame"]),
        "frame_postprocessed": _binary_metrics(y_true, post_labels),
        "frame_auc": float(roc_auc_score(y_true, raw_scores)) if len(set(y_true)) == 2 else None,
        "event": {"precision": event_p, "recall": event_r,
                  "f1": 2 * event_p * event_r / (event_p + event_r) if event_p + event_r else 0.0,
                  "predicted": pred_total, "labeled": gt_total},
        "recording": _binary_metrics(rec_true, rec_pred),
        "frame_confusion_postprocessed": confusion_matrix(y_true, post_labels, labels=[0, 1]).tolist(),
    }
    results = json.loads(json.dumps(results, default=float))
    if verbose:
        log.info("Evaluation on %s split:\n%s", split, json.dumps(results, indent=2))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test", choices=["train", "val", "test"])
    parser.add_argument("--weights", default=os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt"))
    parser.add_argument("--onnx", default=None)
    parser.add_argument("--out", default=None, help="Write metrics JSON here")
    parser.add_argument("--tune", action="store_true",
                        help="Re-tune post-processing on the val split and overwrite models/thresholds.json first")
    parser.add_argument("--objective", default="mean", choices=["mean", "frame", "event"],
                        help="What --tune maximises: mean of frame and event F1 (default), or one of them")
    args = parser.parse_args()

    predict = inference.load_predictor(args.weights, args.onnx)
    if args.tune:
        with open(config.THRESHOLDS_FILE, "w") as f:
            json.dump(tune_thresholds(predict, objective=args.objective), f, indent=2)
    metrics = evaluate_split(predict, args.split)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(metrics, f, indent=2)
