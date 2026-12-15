"""
Runs the trained (or ONNX-exported) BS-SED-UNet on a .wav recording.

The recording is cut into 5 s clips with 50% overlap; each clip yields 500
frame probabilities in a single forward pass, and overlapping clips are
averaged. Scores are then smoothed exactly like FISC-net's inference.py,
and the recording score is the maximum linear-softmax pooled probability
(paper eq. 13) over its 5 s windows.

Usage:
    python inference.py path/to/recording.wav
    python inference.py path/to/recording.wav --onnx models/bs_sed_unet.onnx
"""

import argparse
import csv
import json
import logging
import os

import numpy as np
from scipy.ndimage import median_filter

import config
import features

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def load_predictor(weights_path=None, onnx_path=None):
    """Return predict(batch of standardized MFCC clips) -> (batch, 500) probabilities."""
    if onnx_path:
        import onnxruntime as ort
        session = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
        name = session.get_inputs()[0].name
        # The exported graph has a fixed batch of 1, as it runs on the MCU.
        return lambda batch: np.concatenate([session.run(None, {name: clip[None].astype(np.float32)})[0]
                                             for clip in batch])

    import torch
    from model import load_deploy_model
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = load_deploy_model(weights_path, device)

    def predict(batch):
        with torch.no_grad():
            return model(torch.from_numpy(batch.astype(np.float32)).to(device)).cpu().numpy()

    return predict


def clip_inputs(logmel, stats):
    """Cut a recording's log-Mel frames into standardized 500-frame MFCC clips."""
    starts = features.clip_starts(len(logmel))
    clips = np.stack([features.periodic_extend(logmel[s:s + config.N_FRAMES]) for s in starts])
    return features.standardize(features.logmel_to_mfcc(clips), stats), starts


def predict_frames(predict, logmel, stats):
    """Frame probabilities for a whole recording, averaging overlapping clips
    and, for recordings shorter than a clip, the periodic copies of a frame."""
    clips, starts = clip_inputs(logmel, stats)
    probs = predict(clips)
    n_frames = len(logmel)
    total = np.zeros(n_frames, dtype=np.float64)
    count = np.zeros(n_frames, dtype=np.float64)
    for start, clip_probs in zip(starts, probs):
        index = start + np.arange(config.N_FRAMES)
        if n_frames < config.N_FRAMES:
            index = index % n_frames
        np.add.at(total, index, clip_probs)
        np.add.at(count, index, 1)
    return (total / np.maximum(count, 1)).astype(np.float32)


def _smooth_binary_runs(labels, min_length, max_gap):
    """Remove short positive runs and bridge small gaps within one recording."""
    labels = np.asarray(labels, dtype=np.int8).copy()
    if max_gap:
        positive = np.flatnonzero(labels)
        for left, right in zip(positive, positive[1:]):
            if 0 < right - left - 1 <= max_gap:
                labels[left:right + 1] = 1
    run_start = None
    for index in range(len(labels) + 1):
        if index < len(labels) and labels[index] and run_start is None:
            run_start = index
        elif (index == len(labels) or not labels[index]) and run_start is not None:
            if index - run_start < min_length:
                labels[run_start:index] = 0
            run_start = None
    return labels


def default_thresholds():
    """Post-processing parameters from config.py. "low" = None disables hysteresis."""
    return {"frame": config.FRAME_POSITIVE_THRESHOLD, "low": None, "kernel": config.PROB_SMOOTH_KERNEL,
            "min_run": config.MIN_POSITIVE_RUN_FRAMES, "max_gap": config.MAX_NEGATIVE_GAP_FRAMES,
            "recording": config.RECORDING_POSITIVE_THRESHOLD}


def load_thresholds(path=config.THRESHOLDS_FILE):
    """Validation-tuned parameters written by train.py / evaluate.py --tune,
    falling back to config defaults for any key the file lacks."""
    thresholds = default_thresholds()
    if os.path.isfile(path):
        with open(path) as f:
            thresholds.update(json.load(f))
    return thresholds


def smooth_scores(raw_scores, kernel):
    return median_filter(raw_scores, size=kernel, mode="nearest") if kernel > 1 else raw_scores


def binarize(scores, high, low=None):
    """Plain threshold, or hysteresis: a run of frames >= low becomes an
    event only if at least one of its frames reaches high."""
    if low is None:
        return scores >= high
    labels = np.zeros(len(scores), dtype=bool)
    for start, end in events_from_labels(scores >= low):
        if scores[start:end].max() >= high:
            labels[start:end] = True
    return labels


def postprocess(raw_scores, thresholds=None):
    """Median-smooth scores, threshold (optionally with hysteresis), then
    drop short runs and bridge small gaps."""
    t = thresholds or default_thresholds()
    scores = smooth_scores(raw_scores, t["kernel"])
    labels = _smooth_binary_runs(binarize(scores, t["frame"], t["low"]), t["min_run"], t["max_gap"])
    return scores, labels


def recording_score(scores):
    """Max over 5 s windows of sum(p^2)/sum(p) (paper eq. 13)."""
    pooled = []
    for start in features.clip_starts(len(scores)):
        p = np.clip(scores[start:start + config.N_FRAMES], 1e-5, 1.0)
        pooled.append(float(np.sum(p * p) / (np.sum(p) + 1e-7)))
    return max(pooled) if pooled else 0.0


def recording_prediction(scores, labels, threshold=config.RECORDING_POSITIVE_THRESHOLD):
    """Recording is positive if its pooled score passes and it has a positive frame."""
    score = recording_score(scores)
    positive_frames = int(np.sum(labels))
    label = "bowel_sound" if positive_frames and score >= threshold else "no_bowel_sound"
    return label, score, positive_frames


def events_from_labels(labels):
    """[(start_frame, end_frame_exclusive)] of each positive run."""
    padded = np.concatenate([[0], np.asarray(labels, dtype=np.int8), [0]])
    edges = np.flatnonzero(np.diff(padded))
    return list(zip(edges[::2], edges[1::2]))


def classify_recording(wav_path, predict, stats, thresholds):
    logmel = features.logmel_frames(features.load_audio(wav_path))
    raw = predict_frames(predict, logmel, stats)
    scores, labels = postprocess(raw, thresholds)
    return raw, scores, labels


def save_results_csv(raw, scores, labels, summary, csv_path):
    columns = ["row_type", "start_sec", "end_sec", "label", "score", "raw_score", "positive_frames"]
    with open(csv_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=columns)
        writer.writeheader()
        for t, (r, s, l) in enumerate(zip(raw, scores, labels)):
            writer.writerow({"row_type": "frame", "start_sec": round(t * config.FRAME_DURATION, 3),
                             "end_sec": round((t + 1) * config.FRAME_DURATION, 3),
                             "label": config.CLASS_NAMES[int(l)], "score": round(float(s), 4),
                             "raw_score": round(float(r), 4)})
        label, score, positive_frames = summary
        writer.writerow({"row_type": "recording_summary", "label": label, "score": round(score, 4),
                         "positive_frames": positive_frames})
    log.info("Saved prediction results to %s", csv_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wav_path")
    parser.add_argument("--weights", default=os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt"),
                        help="PyTorch state_dict from train.py")
    parser.add_argument("--onnx", default=None, help="Path to an exported .onnx model (overrides --weights)")
    parser.add_argument("--csv", default=None, help="CSV output path (default: <recording>_sed_predictions.csv)")
    args = parser.parse_args()

    predict = load_predictor(args.weights, args.onnx)
    thresholds = load_thresholds()
    raw, scores, labels = classify_recording(args.wav_path, predict, features.load_norm_stats(), thresholds)

    for start, end in events_from_labels(labels):
        log.info("bowel sound [%7.3fs - %7.3fs] peak=%.3f", start * config.FRAME_DURATION,
                 end * config.FRAME_DURATION, float(scores[start:end].max()))
    summary = recording_prediction(scores, labels, thresholds["recording"])
    log.info("Recording prediction: %-16s score=%.3f positive_frames=%d", *summary)

    csv_path = args.csv or os.path.splitext(args.wav_path)[0] + "_sed_predictions.csv"
    save_results_csv(raw, scores, labels, summary, csv_path)
