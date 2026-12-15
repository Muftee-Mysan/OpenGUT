"""
Like-for-like comparison of FISC-Netv1 and BS-SED-UNet on the same test
recordings, 10 ms frame grid, metrics and post-processing search.

Each model's post-processing (threshold, hysteresis, smoothing, run
filtering, recording threshold) is tuned on the same validation split,
then both are scored on the test split. FISC-net is also shown with its
own config defaults. Recordings FISC-net was trained on (if any) are
excluded for both models.

Needs FISC-net scores from Models/FISC-net/export_frame_scores.py (run in
the fisc-net environment) and the current BS-SED-UNet model in models/.

Usage:
    python compare_fiscnet.py
    python compare_fiscnet.py --fisc-scores ../FISC-net/models/frame_scores_tflite.npz
"""

import argparse
import json
import logging
import os

import numpy as np

import config
import features
import inference
from evaluate import evaluate_predictions, load_split_recordings, tune_on_predictions

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
# FISC-net's own post-processing defaults (Models/FISC-net/config.py).
FISC_DEFAULTS = {"frame": 0.5, "low": None, "kernel": 5, "min_run": 2, "max_gap": 1, "recording": 0.5}


def load_fisc_scores(path):
    with np.load(path) as data:
        scores = {name: data[f"score__{name}"] for name in data["recordings"]}
        leaked = set(data["leaked"].tolist())
    return scores, leaked


def align(scores, n):
    """FISC-net and BS-SED-UNet frame counts match for 2 s files; pad/trim otherwise."""
    return scores[:n] if len(scores) >= n else np.pad(scores, (0, n - len(scores)), mode="edge")


def build_predictions(split, fisc_scores, excluded, sed_predict, stats):
    fisc, sed = [], []
    for name, logmel, labels, has_bs in load_split_recordings(split):
        if name in excluded:
            continue
        if name not in fisc_scores:
            raise KeyError(f"No FISC-net scores for {name}; rerun export_frame_scores.py")
        fisc.append((align(fisc_scores[name], len(labels)), labels, has_bs))
        sed.append((inference.predict_frames(sed_predict, logmel, stats), labels, has_bs))
    return fisc, sed


def summary(metrics):
    return {"frame_precision": metrics["frame_postprocessed"]["precision"],
            "frame_recall": metrics["frame_postprocessed"]["recall"],
            "frame_f1": metrics["frame_postprocessed"]["f1"],
            "frame_auc": metrics["frame_auc"],
            "event_precision": metrics["event"]["precision"],
            "event_recall": metrics["event"]["recall"],
            "event_f1": metrics["event"]["f1"],
            "recording_f1": metrics["recording"]["f1"],
            "recording_accuracy": metrics["recording"]["accuracy"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fisc-scores", default=os.path.join(HERE, "..", "FISC-net", "models", "frame_scores.npz"))
    parser.add_argument("--weights", default=os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt"))
    parser.add_argument("--out", default=os.path.join(HERE, "results", "compare_fiscnet.json"))
    args = parser.parse_args()
    os.makedirs(os.path.dirname(args.out), exist_ok=True)

    fisc_scores, leaked = load_fisc_scores(args.fisc_scores)
    if leaked:
        log.warning("Excluding %d recordings that FISC-net was trained on", len(leaked))
    stats = features.load_norm_stats()
    sed_predict = inference.load_predictor(args.weights)

    fisc_val, sed_val = build_predictions("val", fisc_scores, leaked, sed_predict, stats)
    fisc_test, sed_test = build_predictions("test", fisc_scores, leaked, sed_predict, stats)
    log.info("Validation recordings: %d, test recordings: %d", len(fisc_val), len(fisc_test))

    rows = {
        "FISC-net (own defaults)": evaluate_predictions(fisc_test, dict(FISC_DEFAULTS), verbose=False),
        "FISC-net (tuned on val)": evaluate_predictions(fisc_test, tune_on_predictions(fisc_val), verbose=False),
        "BS-SED-UNet (tuned on val)": evaluate_predictions(sed_test, tune_on_predictions(sed_val), verbose=False),
    }
    results = {name: {"summary": summary(m), "postprocessing": m["postprocessing"]} for name, m in rows.items()}
    results["_setup"] = {"test_recordings": len(fisc_test), "val_recordings": len(fisc_val),
                         "excluded_fiscnet_train_recordings": sorted(leaked),
                         "fisc_scores": os.path.abspath(args.fisc_scores),
                         "bs_sed_unet": {"clip_seconds": config.CLIP_DURATION, "n_mfcc": config.N_MFCC,
                                         "decoder_freq_up_stages": config.DECODER_FREQ_UP_STAGES}}
    with open(args.out, "w") as f:
        json.dump(results, f, indent=2)

    columns = ["frame_precision", "frame_recall", "frame_f1", "frame_auc",
               "event_precision", "event_recall", "event_f1", "recording_f1"]
    labels = ["frame P", "frame R", "frame F1", "frame AUC", "event P", "event R", "event F1", "rec F1"]
    print(f"\nTest split: {len(fisc_test)} recordings (same recordings, frames and metrics for all rows)\n")
    print(f"{'model':<28}" + "".join(f"{h:>11}" for h in labels))
    for name, result in results.items():
        if name.startswith("_"):
            continue
        print(f"{name:<28}" + "".join(f"{result['summary'][c]:>11.3f}" for c in columns))
    print(f"\nPost-processing per row and full results: {args.out}")


if __name__ == "__main__":
    main()
