"""
Trains single-pass FISC-Net on BS-SED-UNet's cached clips: 2 s of log-Mel
frames in, one bowel-sound probability per 10 ms frame out.

Loss is per-frame binary cross-entropy with bowel-sound frames up-weighted
(they are ~7% of frames). Augmentation: circular time shift and Gaussian
noise. The epoch with the best validation PR-AUC is kept.

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../BS-SED-UNet: python preprocessing.py      # once, builds data/clips.npz
    ../FISC-net/fisc-net/bin/python train.py
"""

import json
import logging
import os

import numpy as np
import pandas as pd
import tensorflow as tf

import settings
import scoring
from settings import sed
from model import build_fiscnet_sp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

tf.random.set_seed(settings.RANDOM_SEED)


def load_clips():
    """{"train" / "val": (logmel (N, 200, 40), frame labels (N, 200))}."""
    for path in (sed.FEATURES_FILE, sed.RECORDINGS_FILE):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{path} not found. Run preprocessing.py in {settings.SED_DIR} first.")
    split_of_rec = pd.read_csv(sed.RECORDINGS_FILE)["split"].to_numpy()
    with np.load(sed.FEATURES_FILE) as data:
        logmel, labels = data["logmel"].astype(np.float32), data["labels"].astype(np.float32)
        clip_split = split_of_rec[data["recording"]]
    if logmel.shape[1:] != (settings.N_FRAMES, settings.N_MELS):
        raise ValueError(f"Cached clips are {logmel.shape[1:]}, but BS-SED-UNet's config.py now gives "
                         f"{(settings.N_FRAMES, settings.N_MELS)}; rerun its preprocessing.py")
    return {part: (logmel[clip_split == part], labels[clip_split == part]) for part in ("train", "val")}


def make_dataset(logmel, labels, stats, pos_weight, training=False):
    ds = tf.data.Dataset.from_tensor_slices((scoring.standardize(logmel, stats), labels[..., None]))
    if not training:
        return ds.batch(settings.BATCH_SIZE).prefetch(tf.data.AUTOTUNE)

    def augment(clip, frame_labels):
        shift = tf.random.uniform([], -settings.MAX_TIME_SHIFT_FRAMES, settings.MAX_TIME_SHIFT_FRAMES + 1,
                                  dtype=tf.int32)
        clip = tf.roll(clip, shift, axis=0)
        frame_labels = tf.roll(frame_labels, shift, axis=0)
        clip = clip + tf.random.normal(tf.shape(clip), stddev=settings.GAUSSIAN_NOISE_STD)
        # Per-frame loss weights: Keras applies a (batch, frames) sample weight frame by frame.
        frame_weights = 1.0 + (pos_weight - 1.0) * frame_labels[:, 0]
        return clip, frame_labels, frame_weights

    ds = ds.shuffle(len(logmel), seed=settings.RANDOM_SEED, reshuffle_each_iteration=True)
    return ds.map(augment, num_parallel_calls=tf.data.AUTOTUNE).batch(settings.BATCH_SIZE).prefetch(tf.data.AUTOTUNE)


def build_datasets():
    """Return (train_ds, val_ds, stats); also writes models/norm_stats.npz."""
    clips = load_clips()
    train_logmel, train_labels = clips["train"]

    # z-score per Mel band, from training frames only.
    stats = {"mean": train_logmel.mean(axis=(0, 1)), "std": train_logmel.std(axis=(0, 1)) + 1e-6}
    os.makedirs(settings.MODEL_DIR, exist_ok=True)
    np.savez(settings.NORM_STATS_FILE, **stats)

    positive = float(train_labels.mean())
    pos_weight = (1.0 - positive) / positive if settings.USE_POS_WEIGHT and positive else 1.0
    log.info("train clips=%d val clips=%d bs_frames=%.2f%% pos_weight=%.2f", len(train_labels),
             len(clips["val"][1]), 100.0 * positive, pos_weight)
    return (make_dataset(train_logmel, train_labels, stats, pos_weight, training=True),
            make_dataset(*clips["val"], stats, pos_weight), stats)


def compile_model(model, learning_rate):
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate),
        loss="binary_crossentropy",
        metrics=[tf.keras.metrics.AUC(curve="PR", name="pr_auc")],
    )


def train():
    train_ds, val_ds, stats = build_datasets()

    model = build_fiscnet_sp()
    compile_model(model, settings.LEARNING_RATE)
    model.summary(print_fn=log.info)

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

    scoring.evaluate_model(scoring.keras_predictor(model), stats)
    return model


if __name__ == "__main__":
    train()
