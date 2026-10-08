"""
Spots bowel sounds in a .wav recording with a trained EffUNet.

The recording is cut into back-to-back segments (config.SEGMENT_SECONDS);
each yields one bowel-sound probability per 10 ms frame in a single
forward pass. Runs of frames at or above the threshold are the events.

Usage:
    python inference.py path/to/recording.wav
    python inference.py path/to/recording.wav --threshold 0.4 --csv events.csv
"""

import argparse
import csv
import logging
import os

import torch

import config
import dataset
import features
from evaluate import predict_segments
from model import load_model

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def spot(wav_path, model, mean, std, device, threshold=config.BS_THRESHOLD):
    """Return (per-frame probabilities, [(start_sec, end_sec, peak probability)])."""
    logmel = features.logmel_frames(features.load_audio(wav_path))
    x, _, starts = dataset.cut_segments(logmel, mean, std)
    probs = dataset.stitch(predict_segments(model, x, device), starts, len(logmel))
    positive = probs >= threshold
    events = [(start, end, float(probs[a:b].max()))
              for (start, end), (a, b) in zip(features.frames_to_events(positive), features.runs(positive))]
    return probs, events


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wav_path")
    parser.add_argument("--weights", default=config.WEIGHTS_FILE)
    parser.add_argument("--threshold", type=float, default=config.BS_THRESHOLD)
    parser.add_argument("--csv", default=None, help="Output path (default: <recording>_effunet_events.csv)")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, mean, std = load_model(args.weights, device)
    probs, events = spot(args.wav_path, model, mean, std, device, args.threshold)
    for start, end, peak in events:
        log.info("bowel sound [%8.3fs - %8.3fs] peak=%.3f", start, end, peak)
    total = sum(end - start for start, end, _ in events)
    log.info("%d events, %.2f s of bowel sound in %.1f s", len(events), total, len(probs) * config.FRAME_DURATION)

    csv_path = args.csv or os.path.splitext(args.wav_path)[0] + "_effunet_events.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["start_sec", "end_sec", "peak_score"])
        writer.writerows((round(start, 4), round(end, 4), round(peak, 4)) for start, end, peak in events)
    log.info("Saved events to %s", csv_path)
