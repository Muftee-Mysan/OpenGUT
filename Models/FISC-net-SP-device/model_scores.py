"""
Frame scores of the board's FISC-net model for a recording, as
analyze_recording.py computes them (body microphone, device features with
"floor" normalisation, the int8 model, a new 1 s clip every second,
overlapping clips averaged): one score per 10 ms frame, NaN where no clip
covers the frame (the last part of a recording shorter than a clip).

Used by classify_bs.py to check each signal-detected event (the model
gate) and by the annotator for its model-score lane. TensorFlow is imported
only when the first scores are requested.
"""

import os

import numpy as np

FPS = 100                     # model frames per second (10 ms)
SLACK_S = 0.02                # event peak: frames this far outside the event count too

HERE = os.path.dirname(os.path.abspath(__file__))
_predictors = {}


def model_files(model="1s"):
    import analyze_recording as ar
    folder, tflite, clip_frames = ar.MODELS[model]
    folder = os.path.join(HERE, folder)
    return os.path.join(folder, tflite), os.path.join(folder, "norm_stats.npz"), clip_frames


def frame_scores(path, model="1s"):
    """Model score per 10 ms frame of the recording's body (right) microphone."""
    import analyze_recording as ar
    import device_features
    import scoring
    tflite, norm_stats, clip_frames = model_files(model)
    if model not in _predictors:
        _predictors[model] = (scoring.tflite_predictor(tflite), scoring.load_norm_stats(norm_stats))
    predict, stats = _predictors[model]
    y, _ = ar.load_channel(path, "right")
    normalized = device_features.subtract_floor(device_features.logmel_from_samples(y))
    return ar.frame_scores(predict, normalized, stats, clip_frames).astype(np.float32)


def event_peak(scores, start_s, end_s):
    """Highest model score during an event (NaN when no frame there was scored)."""
    a = max(0, int(np.floor((start_s - SLACK_S) * FPS)))
    b = int(np.ceil((end_s + SLACK_S) * FPS)) + 1
    seg = scores[a:b]
    seg = seg[~np.isnan(seg)]
    return float(seg.max()) if len(seg) else float("nan")


def signature(model="1s"):
    """Changes when the model files or this module change (for caches)."""
    tflite, norm_stats, _ = model_files(model)
    return [model, os.stat(tflite).st_mtime, os.stat(norm_stats).st_mtime, os.stat(__file__).st_mtime]
