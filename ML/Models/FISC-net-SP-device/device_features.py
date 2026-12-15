"""
Feature extraction as a wearable can run it live, replacing the two steps
of BS-SED-UNet's features.py that need the whole recording in advance:

    peak normalisation  dividing by the loudest sample of the recording is
                        dropped. The audio keeps the microphone's gain, and
                        the level is normalised on the log-Mel values
                        instead: against the running background level
                        (subtract_floor) or per 2 s clip (normalize_clips).
    band-pass filter    zero-phase (forwards and backwards) becomes one
                        forward pass of the same Butterworth filter, which
                        can run sample by sample.

Everything else (8 kHz, 20 ms Hamming frames every 10 ms, 512-point FFT,
40 log-Mel bands) is features.logmel_frames, unchanged.

On the device, per 10 ms frame: filter 80 new samples, window the last
160, FFT, 40 Mel bands, log10, level normalisation. Per 2 s clip: z-score
with norm_stats.npz, quantize with the model's input scale and zero point.
"""

import numpy as np
import librosa
from scipy.signal import butter, sosfilt

import device_settings  # noqa: F401  (sets up the import path)
from settings import sed
import features                      # BS-SED-UNet/features.py

_SOS = butter(sed.BUTTERWORTH_ORDER, [sed.BANDPASS_LOW_HZ, sed.BANDPASS_HIGH_HZ],
              btype="bandpass", fs=sed.SAMPLE_RATE, output="sos")


def load_logmel(path):
    """Log-Mel frames (n_frames, N_MELS) of a recording at its own gain."""
    y, _ = librosa.load(path, sr=sed.SAMPLE_RATE, mono=True)
    return logmel_from_samples(y)


def logmel_from_samples(y):
    """Log-Mel frames of 8 kHz samples in [-1, 1]."""
    return features.logmel_frames(sosfilt(_SOS, y).astype(np.float32))


def subtract_floor(logmel):
    """Subtract the running background level from a recording's log-Mel
    frames (n_frames, N_MELS).

    Scaling the audio by a gain adds one constant to every log-Mel value,
    and to the background level, so the difference does not depend on the
    gain. The level is a low percentile of the recent frame levels, so that
    bowel sounds, however long, do not raise it. It is recomputed once per
    update period from the frames captured so far (at most the trailing
    window) and applied to the frames of that period: nothing later than
    the clip being scored is used."""
    frame_level = logmel.mean(axis=1)
    block = int(round(device_settings.FLOOR_UPDATE_SEC / sed.FRAME_DURATION))
    window = int(round(device_settings.FLOOR_WINDOW_SEC / sed.FRAME_DURATION))
    out = np.empty_like(logmel)
    for start in range(0, len(logmel), block):
        end = min(start + block, len(logmel))
        floor = np.percentile(frame_level[max(0, end - window):end], device_settings.FLOOR_PERCENTILE)
        out[start:end] = logmel[start:end] - floor
    return out


def normalize_clips(logmel, norm):
    """Per-clip level normalisation of clips (..., N_FRAMES, N_MELS).

    "clip" subtracts each clip's mean log-Mel value, which removes the
    gain. "none" and "floor" leave the clips as cached ("floor" clips had
    subtract_floor applied to their recording by prepare_device.py)."""
    if norm in ("none", "floor"):
        return logmel
    if norm == "clip":
        return logmel - logmel.mean(axis=(-2, -1), keepdims=True)
    raise ValueError(f"Unknown normalisation '{norm}'")
