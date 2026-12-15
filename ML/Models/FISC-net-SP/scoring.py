"""
Shared by train.py, quantize.py and predict.py: input standardization,
Keras / TFLite predictors, stitching clip outputs back onto a recording's
10 ms timeline, and evaluation.

Evaluation reuses BS-SED-UNet's evaluate.py (same recordings, metrics and
post-processing search), so test_metrics.json here can be read side by
side with Models/BS-SED-UNet/models/test_metrics.json.
"""

import json
import logging
import os

import numpy as np
import tensorflow as tf

import settings
import features                      # BS-SED-UNet/features.py
import evaluate as sed_evaluate      # BS-SED-UNet/evaluate.py

log = logging.getLogger(__name__)

# The GPU is shared: take memory as needed instead of all of it.
for _gpu in tf.config.list_physical_devices("GPU"):
    try:
        tf.config.experimental.set_memory_growth(_gpu, True)
    except RuntimeError:
        pass    # the GPU is already in use by the importing script (quantize.py)


def standardize(logmel, stats):
    """(..., N_FRAMES, N_MELS) log-Mel -> z-scored (..., N_FRAMES, N_MELS, 1)."""
    return ((logmel - stats["mean"]) / stats["std"]).astype(np.float32)[..., None]


def load_norm_stats(path=settings.NORM_STATS_FILE):
    with np.load(path) as data:
        return {"mean": data["mean"].astype(np.float32), "std": data["std"].astype(np.float32)}


def keras_predictor(model):
    """predict(batch of standardized clips) -> (batch, N_FRAMES) probabilities."""
    return lambda batch: model.predict(batch, batch_size=settings.BATCH_SIZE, verbose=0)[..., 0]


def tflite_predictor(path):
    interpreter = tf.lite.Interpreter(model_path=path)
    interpreter.allocate_tensors()
    input_index = interpreter.get_input_details()[0]["index"]
    output_index = interpreter.get_output_details()[0]["index"]

    def predict(batch):
        # The converted graph has a fixed batch of 1, as it runs on the device.
        probs = []
        for clip in batch:
            interpreter.set_tensor(input_index, clip[None].astype(np.float32))
            interpreter.invoke()
            probs.append(interpreter.get_tensor(output_index).reshape(-1))
        return np.stack(probs)

    return predict


def load_predictor(keras_path=None, tflite_path=None):
    if tflite_path:
        return tflite_predictor(tflite_path)
    return keras_predictor(tf.keras.models.load_model(keras_path, compile=False))


def predict_frames(predict, logmel, stats):
    """Frame probabilities for a whole recording: one forward pass per clip,
    averaging overlapping clips and, for recordings shorter than a clip, the
    periodic copies of a frame (as BS-SED-UNet's inference.predict_frames)."""
    starts = features.clip_starts(len(logmel))
    clips = np.stack([features.periodic_extend(logmel[s:s + settings.N_FRAMES]) for s in starts])
    probs = predict(standardize(clips, stats))
    n_frames = len(logmel)
    total = np.zeros(n_frames, dtype=np.float64)
    count = np.zeros(n_frames, dtype=np.float64)
    for start, clip_probs in zip(starts, probs):
        index = start + np.arange(settings.N_FRAMES)
        if n_frames < settings.N_FRAMES:
            index = index % n_frames
        np.add.at(total, index, clip_probs)
        np.add.at(count, index, 1)
    return (total / np.maximum(count, 1)).astype(np.float32)


def evaluate_model(predict, stats, tag=""):
    """Tune post-processing on val, score test, and write (tag "" or "_qat"):
        models/thresholds<tag>.json    used by predict.py
        models/test_metrics<tag>.json  frame / event / recording metrics
        models/frame_scores<tag>.npz   raw val+test scores, in the format
                                       BS-SED-UNet/compare_fiscnet.py reads
    """
    names, predictions = {}, {}
    for split in ("val", "test"):
        rows = [(name, predict_frames(predict, logmel, stats), labels, has_bs)
                for name, logmel, labels, has_bs in sed_evaluate.load_split_recordings(split)]
        names[split] = [row[0] for row in rows]
        predictions[split] = [row[1:] for row in rows]

    thresholds = sed_evaluate.tune_on_predictions(predictions["val"])
    metrics = sed_evaluate.evaluate_predictions(predictions["test"], thresholds)

    os.makedirs(settings.MODEL_DIR, exist_ok=True)
    with open(os.path.join(settings.MODEL_DIR, f"thresholds{tag}.json"), "w") as f:
        json.dump(thresholds, f, indent=2)
    with open(os.path.join(settings.MODEL_DIR, f"test_metrics{tag}.json"), "w") as f:
        json.dump(metrics, f, indent=2)

    scores = {name: raw for split in ("val", "test")
              for name, (raw, _, _) in zip(names[split], predictions[split])}
    scores_path = os.path.join(settings.MODEL_DIR, f"frame_scores{tag}.npz")
    # Same split as BS-SED-UNet by construction, so no recording is "leaked".
    np.savez_compressed(scores_path, recordings=np.array(list(scores)), leaked=np.array([], dtype=str),
                        **{f"score__{name}": s for name, s in scores.items()})
    log.info("Wrote thresholds, test metrics and frame scores (%s) to %s", scores_path, settings.MODEL_DIR)
    return metrics
