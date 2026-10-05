"""
Trains single-pass FISC-Net on the real recordings of
datasets/bowel-sounds/bowel-sounds-data-2, in one of two ways:

    (default)    from scratch, no synthetic clips: the baseline
    --finetune   starting from the synthetic-trained model in models/
                 (train_synth.py), at a tenth of the learning rate

Both runs use FISC-net-SP's train.py on the same data-2 clip cache: they
train on the train recordings, keep the epoch with the best validation
PR-AUC, tune post-processing on the validation recording and score the
test recording, so their test_metrics.json can be read side by side.
Inputs are z-scored with the data-2 training statistics in both.

Outputs in models_data2_scratch/ or models_data2_finetune/:
    fiscnet_sp.keras, norm_stats.npz, history.json
    thresholds.json, test_metrics.json, frame_scores.npz

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python prepare_data2.py      # once
    ../FISC-net/fisc-net/bin/python train_data2.py
    ../FISC-net/fisc-net/bin/python train_data2.py --finetune
"""

import argparse
import json
import logging
import os

import tensorflow as tf

import synth_settings
import settings
import scoring
import train as sp_train             # FISC-net-SP/train.py

log = logging.getLogger(__name__)

FINETUNE_LEARNING_RATE = settings.LEARNING_RATE / 10


def finetune(pretrained):
    """FISC-net-SP's train(), starting from a trained model instead of a new one."""
    train_ds, val_ds, stats = sp_train.build_datasets()

    model = tf.keras.models.load_model(pretrained, compile=False)
    log.info("Fine-tuning %s", pretrained)
    sp_train.compile_model(model, FINETUNE_LEARNING_RATE)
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--finetune", action="store_true",
                        help="Start from the synthetic-trained model instead of from scratch")
    args = parser.parse_args()

    if not os.path.isfile(synth_settings.DATA2_CLIPS_FILE):
        raise FileNotFoundError(f"{synth_settings.DATA2_CLIPS_FILE} not found. Run prepare_data2.py first.")
    pretrained = settings.KERAS_MODEL    # models/fiscnet_sp.keras, before the output paths move
    synth_settings.use_data2()
    if args.finetune:
        if not os.path.isfile(pretrained):
            raise FileNotFoundError(f"{pretrained} not found. Run train_synth.py first.")
        synth_settings.use_model_dir("models_data2_finetune")
        finetune(pretrained)
    else:
        synth_settings.use_model_dir("models_data2_scratch")
        sp_train.train()
