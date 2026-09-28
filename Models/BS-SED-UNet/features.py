"""
Signal preprocessing and feature extraction shared by preprocessing.py
(training) and inference.py, so both see identical features.

Pipeline (paper Sec. II-B): peak-normalise to [-1, 1] -> 5th-order
Butterworth band-pass 10-1000 Hz -> 20 ms Hamming frames every 10 ms ->
40 log-Mel bands -> DCT -> 40 MFCCs -> z-score with training-set stats.
"""

import math

import numpy as np
import librosa
from scipy.fft import dct
from scipy.signal import butter, sosfiltfilt

import config

_MEL_FILTERS = librosa.filters.mel(sr=config.SAMPLE_RATE, n_fft=config.N_FFT, n_mels=config.N_MELS,
                                   fmin=config.MEL_FMIN, fmax=config.MEL_FMAX)
_WINDOW = np.hamming(config.WIN_LENGTH).astype(np.float32)


def load_audio(path):
    y, _ = librosa.load(path, sr=config.SAMPLE_RATE, mono=True)
    return preprocess_waveform(y)


def preprocess_waveform(y):
    peak = np.max(np.abs(y)) if len(y) else 0.0
    if peak > 0:
        y = y / peak
    sos = butter(config.BUTTERWORTH_ORDER, [config.BANDPASS_LOW_HZ, config.BANDPASS_HIGH_HZ],
                 btype="bandpass", fs=config.SAMPLE_RATE, output="sos")
    # sosfiltfilt needs more samples than its edge padding; skip tiny inputs.
    return sosfiltfilt(sos, y).astype(np.float32) if len(y) > 100 else y.astype(np.float32)


def num_frames(n_samples):
    """One frame per 10 ms cell (a trailing partial cell counts)."""
    return max(1, math.ceil(n_samples / config.HOP_LENGTH))


def logmel_frames(y):
    """Log-Mel (n_frames, N_MELS); frame t is centred on cell t's midpoint."""
    n = num_frames(len(y))
    pad_left = (config.WIN_LENGTH - config.HOP_LENGTH) // 2
    needed = (n - 1) * config.HOP_LENGTH + config.WIN_LENGTH
    y = np.pad(y, (pad_left, max(0, needed - pad_left - len(y))))[:needed]
    frames = librosa.util.frame(y, frame_length=config.WIN_LENGTH, hop_length=config.HOP_LENGTH, axis=0)
    spectrum = np.abs(np.fft.rfft(frames * _WINDOW, n=config.N_FFT, axis=1)) ** 2
    mel = spectrum @ _MEL_FILTERS.T
    return np.log10(mel + config.LOG_EPS).astype(np.float32)


def logmel_to_mfcc(logmel):
    """DCT-II (orthonormal) over the Mel axis; matches tf.signal.dct in train.py."""
    return dct(logmel, type=2, norm="ortho", axis=-1)[..., :config.N_MFCC].astype(np.float32)


def standardize(mfcc, stats):
    return (mfcc - stats["mean"]) / stats["std"]


def load_norm_stats(path=config.NORM_STATS_FILE):
    with np.load(path) as data:
        return {"mean": data["mean"].astype(np.float32), "std": data["std"].astype(np.float32)}


def frame_labels(n_frames, positive_intervals):
    """Cell t = [t*10 ms, (t+1)*10 ms) is positive if it overlaps any event,
    the same rule FISC-net uses for its 10 ms frames."""
    labels = np.zeros(n_frames, dtype=np.uint8)
    for start, end in positive_intervals:
        first = max(0, int(math.floor(start / config.FRAME_DURATION)))
        last = min(n_frames, int(math.ceil(end / config.FRAME_DURATION)))
        labels[first:last] = 1
    return labels


def clip_starts(n_frames):
    """Start frames of the 5 s / 50%-overlap clips covering a recording."""
    hop = config.CLIP_HOP_LENGTH // config.HOP_LENGTH
    if n_frames <= config.N_FRAMES:
        return [0]
    starts = list(range(0, n_frames - config.N_FRAMES + 1, hop))
    if starts[-1] + config.N_FRAMES < n_frames:
        starts.append(n_frames - config.N_FRAMES)
    return starts


def periodic_extend(array, length=config.N_FRAMES):
    """Tile axis 0 up to length (paper Sec. II-C2: short recordings, e.g. the
    2 s Kaggle files, are periodically extended to the 5 s clip length)."""
    if len(array) >= length:
        return array
    reps = math.ceil(length / len(array))
    return np.concatenate([array] * reps, axis=0)[:length]


