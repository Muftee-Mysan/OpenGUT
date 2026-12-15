"""
Scores a predict.py CSV against an Audacity-style label file (one
"start<TAB>end<TAB>label" line per event), for recordings that are not part
of the training dataset. Every labelled interval counts as bowel sound.

Frame and event metrics are BS-SED-UNet's (its evaluate.py): 10 ms frames,
and any-overlap event precision / recall.

Usage:
    ../FISC-net/fisc-net/bin/python score_recording.py predictions.csv labels.txt
"""

import argparse
import json

import pandas as pd
from sklearn.metrics import roc_auc_score

import settings                      # noqa: F401  (puts BS-SED-UNet on the import path)
import features                      # BS-SED-UNet/features.py
import evaluate as sed_evaluate      # BS-SED-UNet/evaluate.py


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("predictions_csv", help="CSV written by predict.py")
    parser.add_argument("labels_txt", help="Tab-separated start, end, label")
    args = parser.parse_args()

    frames = pd.read_csv(args.predictions_csv)
    frames = frames[frames["row_type"] == "frame"]
    predicted = (frames["label"] == "bowel_sound").to_numpy()

    events = pd.read_csv(args.labels_txt, sep="\t", header=None, usecols=[0, 1], names=["start", "end"])
    labels = features.frame_labels(len(predicted), list(zip(events["start"], events["end"])))

    hits, n_predicted, found, n_labeled = sed_evaluate.event_counts(labels, predicted)
    precision = hits / n_predicted if n_predicted else 0.0
    recall = found / n_labeled if n_labeled else 0.0
    print(json.dumps({
        "duration_sec": round(len(predicted) * settings.sed.FRAME_DURATION, 2),
        "labeled_bs_frame_fraction": float(labels.mean()),
        "predicted_bs_frame_fraction": float(predicted.mean()),
        "frame": sed_evaluate._binary_metrics(labels, predicted),
        "frame_auc": float(roc_auc_score(labels, frames["raw_score"])) if 0 < labels.sum() < len(labels) else None,
        "event": {"precision": precision, "recall": recall,
                  "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
                  "predicted": int(n_predicted), "labeled": int(n_labeled)},
    }, indent=2, default=float))
