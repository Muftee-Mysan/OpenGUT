"""
A version of the "floor" model small enough for the nRF52840 (256 KB of
RAM, 64 MHz): the same trained weights, run on 1 s of audio at a time
instead of 2 s. Nothing is retrained and models_floor/ is not modified.

The network treats every time step alike, so it accepts a shorter input
as it is. One inference then covers 1 s without overlap, which halves the
model's working memory and its time per second of audio. The price is
context: a frame near the start or end of a clip is scored with less
audio around it (the network looks about 0.3 s to each side), and no
frame is scored twice and averaged. This script measures that price on
the data-2 validation and test recordings.

Outputs in models_floor_1s/:
    ei_fiscnet_sp_1s_int8_full.tflite   int8 model, int8 input / output (upload this)
    ei_fiscnet_sp_1s_int8.tflite        same int8 model with float32 input / output
    ei_fiscnet_sp_1s_float32.tflite     float model
    ei_sample_features.txt              one validation clip as the 4000 input values
    ei_sample_expected.txt              the float model's 100 outputs for that clip
    thresholds.json, test_metrics.json           float model on 1 s clips
    thresholds_ptq.json, test_metrics_ptq.json   int8 model on 1 s clips
    comparison.csv                      2 s model against the 1 s float and int8 models
and firmware/nrf52840_benchmark/bs_feature_tables.h, the feature-code
constants for this model, which is then checked against Python as
check_c_features.py does. The shared feature code and benchmark program
are copied next to it, so that folder holds everything to build.

Model interface: input (1, 100, 40, 1), output (1, 100, 1); in Edge
Impulse, input type "Other" and output type "Freeform".

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python export_nrf52840.py
"""

import json
import logging
import os
import shutil

import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.metrics import average_precision_score, roc_auc_score

import device_settings
import settings
import scoring
import train as sp_train             # FISC-net-SP/train.py
from model import build_fiscnet_sp
import evaluate as sed_evaluate      # BS-SED-UNet/evaluate.py
import make_feature_tables
import check_c_features

log = logging.getLogger(__name__)

CLIP_FRAMES = 100                    # 1 s
OUT_DIR = os.path.join(device_settings.HERE, "models_floor_1s")
TABLES_FILE = os.path.join(device_settings.HERE, "firmware", "nrf52840_benchmark", "bs_feature_tables.h")


def short_model(trained):
    """The trained network rebuilt for CLIP_FRAMES frames, with the same weights."""
    model = build_fiscnet_sp(n_frames=CLIP_FRAMES)
    for layer in trained.layers:
        if layer.get_weights():
            model.get_layer(layer.name).set_weights(layer.get_weights())
    return model


def to_tflite(model, calibration=None, int8_io=False):
    """Float .tflite, or full-integer post-training quantization when
    calibration clips are given (as FISC-net-SP's quantize.py --ptq)."""
    run = tf.function(lambda clip: model(clip, training=False))
    concrete = run.get_concrete_function(tf.TensorSpec([1, CLIP_FRAMES, settings.N_MELS, 1], tf.float32))
    converter = tf.lite.TFLiteConverter.from_concrete_functions([concrete], model)
    if calibration is not None:
        converter.optimizations = [tf.lite.Optimize.DEFAULT]
        converter.representative_dataset = lambda: ([clip[None]] for clip in calibration)
        converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
        if int8_io:
            converter.inference_input_type = converter.inference_output_type = tf.int8
    return converter.convert()


def predict_recording(predict, logmel, stats):
    """Frame probabilities of a recording from consecutive 1 s clips, as the
    device makes them (the last clip is moved back to end with the recording)."""
    n = len(logmel)
    starts = list(range(0, n - CLIP_FRAMES + 1, CLIP_FRAMES))
    if starts[-1] + CLIP_FRAMES < n:
        starts.append(n - CLIP_FRAMES)
    probs = predict(scoring.standardize(np.stack([logmel[s:s + CLIP_FRAMES] for s in starts]), stats))
    scores = np.zeros(n, dtype=np.float32)
    for start, clip_probs in zip(starts, probs):
        scores[start:start + CLIP_FRAMES] = clip_probs
    return scores


def evaluate(predict, stats, recordings, out_dir, tag=""):
    """Tune post-processing on val, score test; returns a row for comparison.csv."""
    predictions = {split: [(predict_recording(predict, logmel, stats), labels, has_bs)
                           for _, logmel, labels, has_bs in recordings[split]] for split in ("val", "test")}
    thresholds = sed_evaluate.tune_on_predictions(predictions["val"])
    metrics = sed_evaluate.evaluate_predictions(predictions["test"], thresholds, verbose=False)
    with open(os.path.join(out_dir, f"thresholds{tag}.json"), "w") as f:
        json.dump(thresholds, f, indent=2)
    with open(os.path.join(out_dir, f"test_metrics{tag}.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    return summary_row(thresholds, metrics, {split: predictions[split][0][:2] for split in predictions})


def summary_row(thresholds, metrics, scores):
    """scores: {"val" / "test": (frame scores, frame labels)}."""
    row = {"val_event_f1": thresholds["val_event_f1"], "val_frame_f1": thresholds["val_frame_f1"],
           "test_event_f1": metrics["event"]["f1"], "test_event_precision": metrics["event"]["precision"],
           "test_event_recall": metrics["event"]["recall"], "test_frame_f1": metrics["frame_postprocessed"]["f1"]}
    for split, (raw, labels) in scores.items():
        row[f"{split}_frame_auc"] = roc_auc_score(labels, raw)
        row[f"{split}_average_precision"] = average_precision_score(labels, raw)
    return row


def reference_row(recordings):
    """The 2 s model as train_device.py scored it (overlapping clips, averaged)."""
    model_dir = device_settings.use_model_dir("floor")
    with open(os.path.join(model_dir, "thresholds.json")) as f:
        thresholds = json.load(f)
    with open(os.path.join(model_dir, "test_metrics.json")) as f:
        metrics = json.load(f)
    with np.load(os.path.join(model_dir, "frame_scores.npz")) as saved:
        scores = {split: (saved[f"score__{recordings[split][0][0]}"], recordings[split][0][2])
                  for split in ("val", "test")}
    return summary_row(thresholds, metrics, scores)


def export(out_dir=OUT_DIR, tables_path=TABLES_FILE):
    device_settings.use_model_dir("floor")
    if not os.path.isfile(settings.KERAS_MODEL):
        raise FileNotFoundError(f"{settings.KERAS_MODEL} not found. Run train_device.py first.")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(tables_path), exist_ok=True)

    stats = scoring.load_norm_stats(settings.NORM_STATS_FILE)
    np.savez(os.path.join(out_dir, "norm_stats.npz"), **stats)
    model = short_model(tf.keras.models.load_model(settings.KERAS_MODEL, compile=False))

    # Calibration: 300 training seconds (each cached 2 s clip is two of them).
    train_logmel = sp_train.load_clips()["train"][0]
    seconds = scoring.standardize(train_logmel.reshape(-1, CLIP_FRAMES, settings.N_MELS), stats)
    calibration = seconds[np.random.default_rng(settings.RANDOM_SEED).permutation(len(seconds))[:300]]

    paths = {kind: os.path.join(out_dir, f"ei_fiscnet_sp_1s_{kind}.tflite") for kind in ("float32", "int8", "int8_full")}
    for kind, tflite_model in (("float32", to_tflite(model)), ("int8", to_tflite(model, calibration)),
                               ("int8_full", to_tflite(model, calibration, int8_io=True))):
        with open(paths[kind], "wb") as f:
            f.write(tflite_model)
        log.info("Wrote %s (%.1f KB)", paths[kind], len(tflite_model) / 1024)
    interpreter = tf.lite.Interpreter(model_path=paths["int8_full"])
    input_scale, input_zero_point = interpreter.get_input_details()[0]["quantization"]
    log.info("int8 input (scale, zero point) = %s, output = %s", (input_scale, input_zero_point),
             interpreter.get_output_details()[0]["quantization"])

    recordings = {split: list(sed_evaluate.load_split_recordings(split)) for split in ("val", "test")}

    # The validation second with the most bowel-sound frames, as a test sample.
    _, val_logmel, val_labels, _ = recordings["val"][0]
    whole = len(val_labels) // CLIP_FRAMES * CLIP_FRAMES
    start = int(val_labels[:whole].reshape(-1, CLIP_FRAMES).sum(axis=1).argmax()) * CLIP_FRAMES
    clip = scoring.standardize(val_logmel[start:start + CLIP_FRAMES], stats)
    expected = scoring.tflite_predictor(paths["float32"])(clip[None])[0]
    np.savetxt(os.path.join(out_dir, "ei_sample_features.txt"), clip.reshape(1, -1), fmt="%.5f", delimiter=", ")
    np.savetxt(os.path.join(out_dir, "ei_sample_expected.txt"), expected.reshape(1, -1), fmt="%.4f", delimiter=", ")

    rows = {"2 s clips, 50% overlap (models_floor, float)": reference_row(recordings),
            "1 s clips, float": evaluate(scoring.keras_predictor(model), stats, recordings, out_dir),
            "1 s clips, int8": evaluate(scoring.tflite_predictor(paths["int8"]), stats, recordings, out_dir, "_ptq")}
    comparison = pd.DataFrame(rows).T.rename_axis("model").round(4)
    comparison.to_csv(os.path.join(out_dir, "comparison.csv"))
    log.info("Accuracy (also in %s):\n%s", os.path.join(out_dir, "comparison.csv"), comparison.T.to_string())

    make_feature_tables.write_tables(stats, float(input_scale), int(input_zero_point), tables_path, CLIP_FRAMES)
    firmware_dir = check_c_features.FIRMWARE_DIR
    for source in ("bs_features.c", "bs_features.h", os.path.join("zephyr_benchmark", "main.cpp")):
        shutil.copy(os.path.join(firmware_dir, source), os.path.dirname(tables_path))
    log.info("Wrote %s; checking the C feature code with it:", tables_path)
    return check_c_features.compare(stats, float(input_scale), int(input_zero_point), tables_path=tables_path,
                                    clip_frames=CLIP_FRAMES)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(0 if export() else 1)
