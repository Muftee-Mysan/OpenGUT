"""
Trains, validates and tests single-pass FISC-Net on synthetic clips only,
using the train/val/test split of the synthetic dataset's clips.csv. No
real recording is read.

Model, loss, augmentation and early stopping are FISC-net-SP's train.py;
post-processing is tuned on the synthetic validation clips and the metrics
are BS-SED-UNet's (its evaluate.py), with every 2 s clip as a recording.

Outputs in models/:
    fiscnet_sp.keras, norm_stats.npz, history.json
    thresholds.json      post-processing tuned on synthetic val
    test_metrics.json    frame / event / recording metrics on synthetic test

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_synth.py      # once
    ../FISC-net/fisc-net/bin/python train_synth.py
"""

import json
import logging
import os

import numpy as np
import tensorflow as tf

import synth_settings
import settings
import scoring
import train as sp_train             # FISC-net-SP/train.py
from model import build_fiscnet_sp
import evaluate as sed_evaluate      # BS-SED-UNet/evaluate.py

log = logging.getLogger(__name__)


def load_synth_clips():
    """{"train" / "val" / "test": (logmel (N, 200, 40), frame labels (N, 200))}."""
    if not os.path.isfile(synth_settings.SYNTH_CLIPS_FILE):
        raise FileNotFoundError(f"{synth_settings.SYNTH_CLIPS_FILE} not found. Run prepare_synth.py first.")
    with np.load(synth_settings.SYNTH_CLIPS_FILE) as data:
        logmel, labels = data["logmel"].astype(np.float32), data["labels"].astype(np.float32)
        split = data["split"]
    if logmel.shape[1:] != (settings.N_FRAMES, settings.N_MELS):
        raise ValueError(f"Cached synthetic clips are {logmel.shape[1:]}, but BS-SED-UNet's config.py now gives "
                         f"{(settings.N_FRAMES, settings.N_MELS)}; rerun prepare_synth.py")
    return {part: (logmel[split == part], labels[split == part]) for part in ("train", "val", "test")}


def evaluate_model(predict, stats, clips):
    """Tune post-processing on synthetic val, score synthetic test."""
    predictions = {}
    for part in ("val", "test"):
        logmel, labels = clips[part]
        raw = predict(scoring.standardize(logmel, stats))
        predictions[part] = [(r, y.astype(np.uint8), int(y.any())) for r, y in zip(raw, labels)]
    thresholds = sed_evaluate.tune_on_predictions(predictions["val"], split="synthetic val")
    metrics = sed_evaluate.evaluate_predictions(predictions["test"], thresholds, split="synthetic test")
    with open(os.path.join(settings.MODEL_DIR, "thresholds.json"), "w") as f:
        json.dump(thresholds, f, indent=2)
    with open(os.path.join(settings.MODEL_DIR, "test_metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    log.info("Wrote thresholds and test metrics to %s", settings.MODEL_DIR)
    return metrics


def train():
    clips = load_synth_clips()
    train_logmel, train_labels = clips["train"]

    # z-score per Mel band, from training frames only.
    stats = {"mean": train_logmel.mean(axis=(0, 1)), "std": train_logmel.std(axis=(0, 1)) + 1e-6}
    os.makedirs(settings.MODEL_DIR, exist_ok=True)
    np.savez(settings.NORM_STATS_FILE, **stats)

    positive = float(train_labels.mean())
    pos_weight = (1.0 - positive) / positive if settings.USE_POS_WEIGHT and positive else 1.0
    log.info("train clips=%d val clips=%d test clips=%d bs_frames=%.2f%% pos_weight=%.2f", len(train_labels),
             len(clips["val"][1]), len(clips["test"][1]), 100.0 * positive, pos_weight)
    train_ds = sp_train.make_dataset(train_logmel, train_labels, stats, pos_weight, training=True)
    val_ds = sp_train.make_dataset(*clips["val"], stats, pos_weight)

    model = build_fiscnet_sp()
    sp_train.compile_model(model, settings.LEARNING_RATE)
    callbacks = [
        tf.keras.callbacks.EarlyStopping(monitor="val_pr_auc", mode="max",
                                         patience=settings.EARLY_STOP_PATIENCE, restore_best_weights=True),
        tf.keras.callbacks.ReduceLROnPlateau(monitor="val_pr_auc", mode="max", factor=0.5, patience=5),
    ]
    history = model.fit(train_ds, validation_data=val_ds, epochs=settings.EPOCHS, callbacks=callbacks)

    model.save(settings.KERAS_MODEL)
    log.info("Saved trained model to %s", settings.KERAS_MODEL)
    with open(os.path.join(settings.MODEL_DIR, "history.json"), "w") as f:
        json.dump({k: [float(v) for v in vals] for k, vals in history.history.items()}, f, indent=2)

    evaluate_model(scoring.keras_predictor(model), stats, clips)
    return model


if __name__ == "__main__":
    train()
