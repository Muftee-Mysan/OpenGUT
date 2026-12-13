"""
Applies Quantization-Aware Training (QAT) to the trained FISC-Netv1
model and exports a quantized .tflite model for edge deployment
(e.g. Raspberry Pi), matching the paper's reported ~4x size reduction
(17.5 MB -> 4.4 MB) with a small accuracy trade-off.

Requires: tensorflow-model-optimization
    pip install tensorflow-model-optimization

Usage:
    python train.py        # first, to produce models/fiscnet_final.keras
    python quantize.py
"""

import os
import logging

print("[QAT revision: standard QAT architecture]", flush=True)
print("[1/6] Importing TensorFlow...", flush=True)
import tensorflow as tf
print("[2/6] Importing TensorFlow Model Optimization...", flush=True)
import tensorflow_model_optimization as tfmot

import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def apply_qat(model_path=os.path.join(config.MODEL_DIR, "fiscnet_final.keras"),
              epochs=10):
    log.info("[3/6] Loading trained model: %s", model_path)
    # QAT compiles a fresh optimizer/loss below; skip restoring the old
    # training state, which is unnecessary and can stall deserialization.
    base_model = tf.keras.models.load_model(model_path, compile=False)
    log.info("[3/6] Trained model loaded")

    log.info("[4/6] Applying quantization-aware-training wrappers")
    q_aware_model = tfmot.quantization.keras.quantize_model(base_model)

    loss = "binary_crossentropy" if config.NUM_CLASSES == 2 else "categorical_crossentropy"
    metrics = ["accuracy"]
    q_aware_model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=config.LEARNING_RATE / 10),
        loss=loss, metrics=metrics,
    )
    q_aware_model.summary(print_fn=log.info)

    log.info("[5/6] Building stratified datasets")
    # Import the training helpers only after model/QAT construction. This
    # keeps model deserialization isolated from the training module setup.
    from train import build_datasets, evaluate
    train_ds, val_ds, test_ds,_ = build_datasets()

    log.info("[6/6] Starting QAT fine-tuning for %d epochs", epochs)
    q_aware_model.fit(train_ds, validation_data=val_ds, epochs=epochs)

    log.info("Post-QAT evaluation on the held-out test set:")
    evaluate(q_aware_model, test_ds)

    # Keep the exact model handed to the converter so float Keras, QAT Keras,
    # and TFLite outputs can be compared on the same audio clip.
    qat_keras_path = os.path.join(config.MODEL_DIR, "fiscnet_qat.keras")
    q_aware_model.save(qat_keras_path)
    log.info("Saved QAT Keras model to %s", qat_keras_path)

    return q_aware_model, test_ds


def convert_to_tflite(q_aware_model, out_path=os.path.join(config.MODEL_DIR, "fiscnet_qat.tflite")):
    log.info("Converting QAT model to TFLite; this may take a short time")
    converter = tf.lite.TFLiteConverter.from_keras_model(q_aware_model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    tflite_model = converter.convert()

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(tflite_model)

    size_kb = len(tflite_model) / 1024
    log.info("Wrote quantized TFLite model to %s (%.1f KB)", out_path, size_kb)
    return out_path


if __name__ == "__main__":
    q_model, test_ds = apply_qat()
    convert_to_tflite(q_model)
