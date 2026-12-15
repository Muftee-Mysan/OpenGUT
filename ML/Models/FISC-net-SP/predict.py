"""
Runs single-pass FISC-Net (Keras or quantized .tflite) on a .wav recording.

The recording is cut into 2 s clips with 50% overlap; each clip yields 200
frame probabilities in one forward pass, and overlapping clips are
averaged. Thresholding, smoothing, event extraction and the CSV layout are
BS-SED-UNet's (its inference.py), with the thresholds train.py /
quantize.py tuned for this model.

Usage:
    ../FISC-net/fisc-net/bin/python predict.py path/to/recording.wav
    ../FISC-net/fisc-net/bin/python predict.py path/to/recording.wav --tflite models/fiscnet_sp_ptq.tflite
"""

import argparse
import json
import logging
import os

import settings
import scoring
from settings import sed
import features                      # BS-SED-UNet/features.py
import inference as sed_inference    # BS-SED-UNet/inference.py

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wav_path")
    parser.add_argument("--keras", default=settings.KERAS_MODEL, help="Path to a .keras model")
    parser.add_argument("--tflite", default=None, help="Path to a .tflite model (overrides --keras)")
    parser.add_argument("--csv", default=None, help="CSV output path (default: <recording>_sp_predictions.csv)")
    args = parser.parse_args()

    # Each exported model has its own tuned thresholds (quantize.py writes them).
    tag = "" if not args.tflite else "_ptq" if "ptq" in os.path.basename(args.tflite) else "_qat"
    thresholds_file = os.path.join(settings.MODEL_DIR, f"thresholds{tag}.json")
    with open(thresholds_file) as f:
        thresholds = json.load(f)

    predict = scoring.load_predictor(args.keras, args.tflite)
    logmel = features.logmel_frames(features.load_audio(args.wav_path))
    raw = scoring.predict_frames(predict, logmel, scoring.load_norm_stats())
    scores, labels = sed_inference.postprocess(raw, thresholds)

    for start, end in sed_inference.events_from_labels(labels):
        log.info("bowel sound [%7.3fs - %7.3fs] peak=%.3f", start * sed.FRAME_DURATION,
                 end * sed.FRAME_DURATION, float(scores[start:end].max()))
    summary = sed_inference.recording_prediction(scores, labels, thresholds["recording"])
    log.info("Recording prediction: %-16s score=%.3f positive_frames=%d", *summary)

    csv_path = args.csv or os.path.splitext(args.wav_path)[0] + "_sp_predictions.csv"
    sed_inference.save_results_csv(raw, scores, labels, summary, csv_path)
