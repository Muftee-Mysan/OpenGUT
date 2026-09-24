"""
Trains FISC-Netv1 on the extracted Mel-spectrogram image dataset.

Usage:
    python preprocessing.py      # once, to build data/features/<class>/*.png
    python train.py
"""

import os
import json
import logging
import glob

import numpy as np
import tensorflow as tf
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split

import config
from model import build_fiscnet

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

tf.random.set_seed(config.RANDOM_SEED)


def build_datasets():
    """Create recording-disjoint train/validation/test frame datasets."""
    import pandas as pd
    if not os.path.isfile(config.FRAME_MANIFEST):
        raise FileNotFoundError(f"Frame manifest not found: {config.FRAME_MANIFEST}. Run preprocessing.py first.")
    frames = pd.read_csv(config.FRAME_MANIFEST)
    required = {"path", "recording", "label"}
    if not required.issubset(frames.columns):
        raise ValueError(f"Invalid frame manifest; expected columns {sorted(required)}")
    label_map = {name: i for i, name in enumerate(config.CLASS_NAMES)}
    frames = frames[frames["label"].isin(label_map)].copy()
    labels = [label_map[label] for label in frames["label"]]
    if not labels or len(set(labels)) != config.NUM_CLASSES:
        raise ValueError("Expected frames for every class; rerun preprocessing.py")

    # Split by recording so overlapping frames from one recording never leak.
    recording_labels = frames.groupby("recording")["label"].apply(
        lambda values: int((values == "bowel_sound").any()))
    recordings = recording_labels.index.to_list()
    train_recordings, test_recordings = train_test_split(
        recordings, test_size=config.TEST_SPLIT, stratify=recording_labels.to_list(),
        random_state=config.RANDOM_SEED)
    train_recordings, val_recordings = train_test_split(
        train_recordings, test_size=config.VAL_SPLIT,
        stratify=[recording_labels[name] for name in train_recordings],
        random_state=config.RANDOM_SEED)

    def frames_for(recording_names):
        selected = frames[frames["recording"].isin(recording_names)]
        return ([os.path.join(config.FEATURES_DIR, path) for path in selected["path"]],
                [label_map[label] for label in selected["label"]])

    train_paths, train_labels = frames_for(train_recordings)
    val_paths, val_labels = frames_for(val_recordings)
    test_paths, test_labels = frames_for(test_recordings)

    def make_dataset(split_paths, split_labels, training=False):
        # Shuffle filenames/labels before decoding. Shuffling after map() would
        # buffer every float image (tens of GB for this frame dataset).
        ds = tf.data.Dataset.from_tensor_slices((split_paths, split_labels))
        if training:
            ds = ds.shuffle(len(split_paths), seed=config.RANDOM_SEED,
                            reshuffle_each_iteration=True)

        def load_image(path, label):
            image = tf.image.resize(tf.io.decode_png(tf.io.read_file(path), channels=3), config.IMG_SIZE) / 255.0
            label = tf.reshape(tf.cast(label, tf.float32), (1,)) if config.NUM_CLASSES == 2 else tf.one_hot(label, config.NUM_CLASSES)
            return image, label

        ds = ds.map(load_image, num_parallel_calls=tf.data.AUTOTUNE)
        return ds.batch(config.BATCH_SIZE).prefetch(tf.data.AUTOTUNE)

    def counts(values):
        return {name: values.count(i) for i, name in enumerate(config.CLASS_NAMES)}
    log.info("Recording-disjoint frame split: train=%s, validation=%s, test=%s", counts(train_labels), counts(val_labels), counts(test_labels))
    return (make_dataset(train_paths, train_labels, True), make_dataset(val_paths, val_labels),
            make_dataset(test_paths, test_labels), train_labels)


def train():
    os.makedirs(config.MODEL_DIR, exist_ok=True)
    train_ds, val_ds, test_ds, train_labels = build_datasets()

    model = build_fiscnet()

    if config.NUM_CLASSES == 2:
        loss = "binary_crossentropy"
        metrics = ["accuracy", tf.keras.metrics.AUC(name="auc")]
    else:
        loss = "categorical_crossentropy"   # matches the paper's stated loss
        metrics = ["accuracy"]

    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=config.LEARNING_RATE),
        loss=loss,
        metrics=metrics,
    )
    model.summary(print_fn=log.info)

    callbacks = [
        tf.keras.callbacks.EarlyStopping(monitor="val_loss", patience=10, restore_best_weights=True),
        tf.keras.callbacks.ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=5),
        tf.keras.callbacks.ModelCheckpoint(
            os.path.join(config.MODEL_DIR, "fiscnet_best.keras"),
            monitor="val_loss", save_best_only=True,
        ),
    ]

    class_weight = None
    if config.USE_CLASS_WEIGHTS:
        class_counts = np.bincount(train_labels, minlength=config.NUM_CLASSES)
        class_weight = {i: len(train_labels) / (config.NUM_CLASSES * count)
                        for i, count in enumerate(class_counts) if count}
        log.info("Training class weights: %s", class_weight)
    history = model.fit(
        train_ds, validation_data=val_ds,
        epochs=config.EPOCHS, callbacks=callbacks, class_weight=class_weight,
    )

    evaluate(model, test_ds)

    final_path = os.path.join(config.MODEL_DIR, "fiscnet_final.keras")
    model.save(final_path)
    log.info("Saved trained model to %s", final_path)

    with open(os.path.join(config.MODEL_DIR, "history.json"), "w") as f:
        json.dump({k: [float(v) for v in vals] for k, vals in history.history.items()}, f, indent=2)

    return model, history


def evaluate(model, test_ds):
    y_true, y_pred = [], []
    for x_batch, y_batch in test_ds:
        preds = model.predict(x_batch, verbose=0)
        if config.NUM_CLASSES == 2:
            y_pred.extend((preds.flatten() > 0.5).astype(int).tolist())
            y_true.extend(y_batch.numpy().flatten().astype(int).tolist())
        else:
            y_pred.extend(np.argmax(preds, axis=1).tolist())
            y_true.extend(np.argmax(y_batch.numpy(), axis=1).tolist())

    log.info("\n" + classification_report(y_true, y_pred, target_names=config.CLASS_NAMES))
    log.info("Confusion matrix:\n%s", confusion_matrix(y_true, y_pred))


if __name__ == "__main__":
    train()
