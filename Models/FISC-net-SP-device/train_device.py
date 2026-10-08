"""
Trains single-pass FISC-Net from scratch on data-2 with device-style
features, to check that accuracy survives the change from the offline
features. Compare models_<norm>/test_metrics.json with
../FISC-net-SP-synth/models_data2_scratch/test_metrics.json: same
recordings, split, model and training, only the features differ.

    --norm floor  level relative to the running background level (default)
    --norm clip   each 2 s clip is level-normalised on its own
    --norm none   fixed gain, no level normalisation

Model, loss, augmentation, early stopping and evaluation are FISC-net-SP's.
The level normalisation is applied to everything the model sees: "floor"
to each recording before it is cut into clips (by prepare_device.py),
"clip" to every clip, in training and when a recording is cut into
overlapping clips for scoring.

Outputs in models_<norm>/:
    fiscnet_sp.keras, norm_stats.npz, history.json, features.json
    thresholds.json, test_metrics.json, frame_scores.npz

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_device.py      # once
    ../FISC-net/fisc-net/bin/python train_device.py
    ../FISC-net/fisc-net/bin/python train_device.py --norm clip
    ../FISC-net/fisc-net/bin/python train_device.py --norm none
"""

import argparse
import json
import logging
import os

import numpy as np
import tensorflow as tf

import device_settings
import device_features
import settings
import scoring
import train as sp_train             # FISC-net-SP/train.py
from model import build_fiscnet_sp

log = logging.getLogger(__name__)


def train(norm):
    model_dir = device_settings.use_model_dir(norm)
    os.makedirs(model_dir, exist_ok=True)

    # Per-clip normalisation happens before the z-score, wherever FISC-net-SP
    # standardizes a clip (its training datasets and scoring.predict_frames).
    zscore = scoring.standardize
    scoring.standardize = lambda logmel, stats: zscore(device_features.normalize_clips(logmel, norm), stats)

    if not os.path.isfile(settings.sed.FEATURES_FILE):
        raise FileNotFoundError(f"{settings.sed.FEATURES_FILE} not found. Run prepare_device.py first.")
    clips = sp_train.load_clips()
    train_logmel, train_labels = clips["train"]

    # z-score per Mel band, from level-normalised training frames only.
    normalized = device_features.normalize_clips(train_logmel, norm)
    stats = {"mean": normalized.mean(axis=(0, 1)), "std": normalized.std(axis=(0, 1)) + 1e-6}
    np.savez(settings.NORM_STATS_FILE, **stats)
    with open(os.path.join(model_dir, "features.json"), "w") as f:
        json.dump({"features": "device_features.load_logmel", "norm": norm}, f, indent=2)

    positive = float(train_labels.mean())
    pos_weight = (1.0 - positive) / positive if settings.USE_POS_WEIGHT and positive else 1.0
    log.info("norm=%s train clips=%d val clips=%d bs_frames=%.2f%% pos_weight=%.2f", norm, len(train_labels),
             len(clips["val"][1]), 100.0 * positive, pos_weight)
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
    with open(os.path.join(model_dir, "history.json"), "w") as f:
        json.dump({k: [float(v) for v in vals] for k, vals in history.history.items()}, f, indent=2)

    scoring.evaluate_model(scoring.keras_predictor(model), stats)
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--norm", default="floor", choices=device_settings.NORMS, help="Level normalisation")
    args = parser.parse_args()
    train(args.norm)
