"""
Exports one of this folder's trained models as .tflite files for Edge
Impulse's "Bring your own model" upload, plus a sample to test them with.

Edge Impulse does not quantize an uploaded .tflite, so the int8 versions
are written here: post-training quantized as in FISC-net-SP's quantize.py,
calibrated on data-2 training clips, and scored on the data-2 test
recording so the accuracy can be checked before uploading.

Upload ei_fiscnet_sp_int8_full.tflite. Edge Impulse only treats a model as
quantized, and estimates its speed as such, when its input and output
tensors are int8 too; the other int8 file has the same weights but takes
and returns float32, which is what the scoring here needs.

Outputs in the model folder (default models_data2_finetune/):
    ei_fiscnet_sp_float32.tflite   float model
    ei_fiscnet_sp_int8_full.tflite int8 model, int8 input / output (upload this)
    ei_fiscnet_sp_int8.tflite      same int8 model with float32 input / output
    ei_sample_features.txt         one validation clip as the 8000 input values
    ei_sample_expected.txt         the float model's 200 outputs for that clip
    thresholds_ptq.json, test_metrics_ptq.json, frame_scores_ptq.npz

Model interface (what to enter in Edge Impulse):
    input   (1, 200, 40, 1) = 8000 values: 200 frames of 10 ms, 40 z-scored
            log-Mel bands each, frame after frame. Input type "Other".
    output  (1, 200, 1): bowel-sound probability of each frame.
            Output type "Freeform".
The int8 input / output scale and zero point are stored in the .tflite and
logged by this script; Edge Impulse applies them to float features itself.
The log-Mel features and the z-scoring (norm_stats.npz) are not part of the
model: the device has to compute them as BS-SED-UNet's features.py does.

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python export_edge_impulse.py
    ../FISC-net/fisc-net/bin/python export_edge_impulse.py --models models_data2_scratch
"""

import argparse
import logging
import os

import numpy as np

import synth_settings
import settings

log = logging.getLogger(__name__)


def export(model_dir):
    # The output paths must move before FISC-net-SP's modules are imported:
    # some of their defaults are read at import time.
    synth_settings.use_model_dir(model_dir)
    synth_settings.use_data2()
    convert_and_score()


def convert_and_score(after_imports=None):
    """Export and score the model in settings.MODEL_DIR, using the clip cache
    FISC-net-SP currently points at. after_imports(scoring), if given, runs
    once FISC-net-SP's scoring module can safely be imported."""
    if not os.path.isfile(settings.KERAS_MODEL):
        raise FileNotFoundError(f"{settings.KERAS_MODEL} not found. Train that model first.")

    import tensorflow as tf
    import quantize                  # FISC-net-SP/quantize.py

    float_path = os.path.join(settings.MODEL_DIR, "ei_fiscnet_sp_float32.tflite")
    int8_path = os.path.join(settings.MODEL_DIR, "ei_fiscnet_sp_int8.tflite")
    full_int8_path = os.path.join(settings.MODEL_DIR, "ei_fiscnet_sp_int8_full.tflite")

    model = tf.keras.models.load_model(settings.KERAS_MODEL, compile=False)
    converter = quantize._converter(model)
    converter.optimizations = []     # plain float32, no weight quantization
    with open(float_path, "wb") as f:
        f.write(converter.convert())
    log.info("Wrote float TFLite model to %s (%.1f KB)", float_path, os.path.getsize(float_path) / 1024)

    _, stats = quantize.post_training_quantize(settings.KERAS_MODEL, int8_path)

    # As in quantize.py, the training helpers are imported only after every
    # model has been loaded: Keras never finishes loading a model once they
    # and TensorFlow Model Optimization are both imported.
    import scoring
    from train import load_clips
    if after_imports:
        after_imports(scoring)

    # The same quantization (same calibration clips), with int8 input / output.
    clips = scoring.standardize(load_clips()["train"][0], stats)
    order = np.random.default_rng(settings.RANDOM_SEED).permutation(len(clips))[:300]
    converter = quantize._converter(model)
    converter.representative_dataset = lambda: ([clips[i:i + 1]] for i in order)
    converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    converter.inference_input_type = converter.inference_output_type = tf.int8
    with open(full_int8_path, "wb") as f:
        f.write(converter.convert())
    interpreter = tf.lite.Interpreter(model_path=full_int8_path)
    log.info("Wrote %s (%.1f KB): input (scale, zero point) = %s, output = %s", full_int8_path,
             os.path.getsize(full_int8_path) / 1024, interpreter.get_input_details()[0]["quantization"],
             interpreter.get_output_details()[0]["quantization"])

    # The validation clip with the most bowel-sound frames, as a test sample.
    val_logmel, val_labels = load_clips()["val"]
    clip = scoring.standardize(val_logmel[int(val_labels.sum(axis=1).argmax())], stats)
    expected = scoring.tflite_predictor(float_path)(clip[None])[0]
    quantized = scoring.tflite_predictor(int8_path)(clip[None])[0]
    np.savetxt(os.path.join(settings.MODEL_DIR, "ei_sample_features.txt"), clip.reshape(1, -1),
               fmt="%.5f", delimiter=", ")
    np.savetxt(os.path.join(settings.MODEL_DIR, "ei_sample_expected.txt"), expected.reshape(1, -1),
               fmt="%.4f", delimiter=", ")
    log.info("Sample clip: largest float vs int8 output difference = %.3f", float(np.abs(expected - quantized).max()))

    log.info("Scoring the int8 model on the data-2 test recording (writes *_ptq.json / .npz):")
    scoring.evaluate_model(scoring.tflite_predictor(int8_path), stats, tag="_ptq")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default="models_data2_finetune",
                        help="Model folder inside this folder (default: the fine-tuned model)")
    args = parser.parse_args()
    export(args.models)
