"""
Exports a device-feature model as .tflite files for Edge Impulse's "Bring
your own model" upload: FISC-net-SP-synth's export_edge_impulse.py, run on
this folder's models_<norm>/ and clip cache. See that script for the
files it writes and for what to enter in Edge Impulse; upload
models_<norm>/ei_fiscnet_sp_int8_full.tflite.

The model input is 200 frames x 40 values computed as device_features.py
describes, level-normalised (--norm) and z-scored with norm_stats.npz.

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python export_device.py
    ../FISC-net/fisc-net/bin/python export_device.py --norm clip
"""

import argparse

import device_settings
import export_edge_impulse as synth_export   # FISC-net-SP-synth/export_edge_impulse.py


def export(norm):
    device_settings.use_model_dir(norm)

    def normalize_before_zscore(scoring):
        # Imported here, after the models are loaded (see convert_and_score).
        import device_features
        zscore = scoring.standardize
        scoring.standardize = lambda logmel, stats: zscore(device_features.normalize_clips(logmel, norm), stats)

    synth_export.convert_and_score(after_imports=normalize_before_zscore)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--norm", default="floor", choices=device_settings.NORMS,
                        help="Which trained model to export: models_<norm>/")
    args = parser.parse_args()
    export(args.norm)
