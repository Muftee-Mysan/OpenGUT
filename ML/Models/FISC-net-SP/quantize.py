"""
Applies Quantization-Aware Training (QAT) to the trained single-pass
FISC-Net and exports an int8 .tflite model, as Models/FISC-net/quantize.py
does for FISC-Netv1. The .tflite model is then scored on the test split.

Follows the same order as Models/FISC-net/quantize.py: TensorFlow and
TensorFlow Model Optimization are imported first, the model is loaded and
wrapped next, and the training helpers are imported only after that.

QAT leaves the dilated conv layers in float32: the converter cannot fold
their SpaceToBatch -> Conv -> BatchToSpace form once fake-quant nodes are
in the graph. --ptq quantizes the trained float model after training
instead (calibrated on training clips), which keeps dilation and is meant
to give an all-int8 graph. Either way the script reports any op that still
runs in float32.

Usage:
    ../FISC-net/fisc-net/bin/python train.py            # first, writes models/fiscnet_sp.keras
    ../FISC-net/fisc-net/bin/python quantize.py         # QAT  -> models/fiscnet_sp_qat.tflite
    ../FISC-net/fisc-net/bin/python quantize.py --ptq   # PTQ  -> models/fiscnet_sp_ptq.tflite
"""

import argparse
import logging

import numpy as np

print("[1/7] Importing TensorFlow...", flush=True)
import tensorflow as tf
print("[2/7] Importing TensorFlow Model Optimization...", flush=True)
import tensorflow_model_optimization as tfmot

import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# The GPU is shared: take memory as needed instead of all of it.
for _gpu in tf.config.list_physical_devices("GPU"):
    tf.config.experimental.set_memory_growth(_gpu, True)


def apply_qat(model_path=settings.KERAS_MODEL, epochs=settings.QAT_EPOCHS):
    log.info("[3/7] Loading trained model: %s", model_path)
    # QAT compiles a fresh optimizer/loss below; skip restoring the old
    # training state, which is unnecessary and can stall deserialization.
    base_model = tf.keras.models.load_model(model_path, compile=False)
    log.info("[3/7] Trained model loaded")

    log.info("[4/7] Applying quantization-aware-training wrappers")
    q_aware_model = tfmot.quantization.keras.quantize_model(base_model)
    q_aware_model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=settings.LEARNING_RATE / 10),
        loss="binary_crossentropy",
        metrics=[tf.keras.metrics.AUC(curve="PR", name="pr_auc")],
    )
    q_aware_model.summary(print_fn=log.info)

    log.info("[5/7] Building datasets")
    # Import the training helpers only after model/QAT construction. This
    # keeps model deserialization isolated from the training module setup.
    from train import build_datasets
    train_ds, val_ds, stats = build_datasets()

    log.info("[6/7] Starting QAT fine-tuning for %d epochs", epochs)
    q_aware_model.fit(train_ds, validation_data=val_ds, epochs=epochs)

    # Keep the exact model handed to the converter so float Keras, QAT Keras
    # and TFLite outputs can be compared on the same clip.
    q_aware_model.save(settings.QAT_KERAS_MODEL)
    log.info("Saved QAT Keras model to %s", settings.QAT_KERAS_MODEL)
    return q_aware_model, stats


def _converter(model):
    """Converter for a fixed batch of 1, as the model runs on the device;
    this also keeps the final Reshape static (no dynamic-sized tensors)."""
    run = tf.function(lambda clip: model(clip, training=False))
    concrete = run.get_concrete_function(
        tf.TensorSpec([1, settings.N_FRAMES, settings.N_MELS, 1], tf.float32))
    converter = tf.lite.TFLiteConverter.from_concrete_functions([concrete], model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    return converter


def _write(tflite_model, out_path):
    with open(out_path, "wb") as f:
        f.write(tflite_model)
    log.info("Wrote quantized TFLite model to %s (%.1f KB)", out_path, len(tflite_model) / 1024)
    report_float_ops(out_path)
    return out_path


def report_float_ops(tflite_path):
    """Log the ops that still compute in float32 (input/output conversion aside)."""
    interpreter = tf.lite.Interpreter(model_path=tflite_path)
    dtype = {d["index"]: d["dtype"] for d in interpreter.get_tensor_details()}
    ops = interpreter._get_ops_details()
    float_ops = [op["op_name"] for op in ops if op["op_name"] not in ("QUANTIZE", "DEQUANTIZE")
                 and any(dtype[i] == np.float32 for i in [*op["inputs"], *op["outputs"]] if i >= 0)]
    if float_ops:
        log.warning("%d of %d ops still run in float32: %s", len(float_ops), len(ops), ", ".join(float_ops))
    else:
        log.info("All %d ops are integer (float32 only at the input/output conversion)", len(ops))


def convert_to_tflite(q_aware_model, out_path=settings.TFLITE_MODEL):
    log.info("[7/7] Converting QAT model to TFLite; this may take a short time")
    return _write(_converter(q_aware_model).convert(), out_path)


def post_training_quantize(model_path=settings.KERAS_MODEL, out_path=settings.PTQ_TFLITE_MODEL,
                           calibration_clips=300):
    """Full-integer post-training quantization of the float model."""
    log.info("Loading trained model: %s", model_path)
    model = tf.keras.models.load_model(model_path, compile=False)

    # Imported after the model is loaded, as in apply_qat.
    import scoring
    from train import load_clips
    stats = scoring.load_norm_stats()
    clips = scoring.standardize(load_clips()["train"][0], stats)
    order = np.random.default_rng(settings.RANDOM_SEED).permutation(len(clips))[:calibration_clips]

    converter = _converter(model)
    converter.representative_dataset = lambda: ([clips[i:i + 1]] for i in order)
    converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    log.info("Calibrating on %d training clips and converting", len(order))
    return _write(converter.convert(), out_path), stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ptq", action="store_true",
                        help="Post-training quantization of the float model instead of QAT")
    args = parser.parse_args()

    if args.ptq:
        tflite_path, stats = post_training_quantize()
    else:
        q_model, stats = apply_qat()
        tflite_path = convert_to_tflite(q_model)
    tag = "_ptq" if args.ptq else "_qat"

    import scoring
    log.info("Scoring the .tflite model (writes models/*%s.json / .npz):", tag)
    scoring.evaluate_model(scoring.tflite_predictor(tflite_path), stats, tag=tag)
