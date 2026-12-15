"""
Runs the synthetic-trained single-pass FISC-Net on a .wav recording.

This is FISC-net-SP's predict.py with the model, normalisation statistics
and thresholds of this folder's models/ (written by train_synth.py); the
arguments and the CSV layout are the same.

Usage:
    ../FISC-net/fisc-net/bin/python predict_synth.py path/to/recording.wav
    ../FISC-net/fisc-net/bin/python predict_synth.py path/to/recording.wav --csv models/recording_synth.csv
"""

import runpy

import synth_settings  # noqa: F401  (points FISC-net-SP's paths at this folder's models/)

if __name__ == "__main__":
    runpy.run_module("predict", run_name="__main__")
