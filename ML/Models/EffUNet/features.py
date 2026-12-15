"""
Audio preprocessing, log-Mel features and frame <-> time conversions shared
by preprocessing.py, evaluate.py and inference.py.

Pipeline (paper "Audio Preprocessing"): resample to 16 kHz -> 60 Hz
high-pass biquad -> 25 ms Hanning frames every 10 ms -> 128 log-Mel bands.
The filterbank follows Kaldi's fbank (per-frame DC removal, 0.97
pre-emphasis, HTK Mel scale from 20 Hz), which is what the AudioSet
pretraining of the encoder (PSLA) used.
"""

import numpy as np
import librosa
from scipy.signal import butter, sosfilt

import config


def _hz_to_mel(hz):
    return 1127.0 * np.log1p(np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_filterbank():
    """Triangular filters, linear in Mel and not area-normalised (Kaldi)."""
    bin_mel = _hz_to_mel(np.arange(config.N_FFT // 2 + 1) * config.SAMPLE_RATE / config.N_FFT)[None]
    edges = np.linspace(_hz_to_mel(config.MEL_FMIN), _hz_to_mel(config.MEL_FMAX), config.N_MELS + 2)
    left, centre, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    rising = (bin_mel - left) / (centre - left)
    falling = (right - bin_mel) / (right - centre)
    return np.maximum(0.0, np.minimum(rising, falling)).astype(np.float32)


_MEL_FILTERS = _mel_filterbank()
_WINDOW = np.hanning(config.WIN_LENGTH).astype(np.float32)
_LOG_FLOOR = float(np.finfo(np.float32).eps)


def load_audio(path):
    y, _ = librosa.load(path, sr=config.SAMPLE_RATE, mono=True)
    sos = butter(2, config.HIGHPASS_HZ, btype="highpass", fs=config.SAMPLE_RATE, output="sos")
    return sosfilt(sos, y).astype(np.float32)


def num_frames(n_samples):
    """Frames that fit wholly inside the signal (no edge padding)."""
    return max(0, 1 + (n_samples - config.WIN_LENGTH) // config.HOP_LENGTH)


def logmel_frames(y, chunk=20000):
    """Log-Mel (n_frames, N_MELS); frame k spans samples [k*HOP, k*HOP + WIN)."""
    n = num_frames(len(y))
    if n == 0:
        return np.zeros((0, config.N_MELS), dtype=np.float32)
    frames = librosa.util.frame(y, frame_length=config.WIN_LENGTH, hop_length=config.HOP_LENGTH, axis=0)
    out = np.empty((n, config.N_MELS), dtype=np.float32)
    for start in range(0, n, chunk):        # long recordings: keep the FFT buffer small
        x = frames[start:start + chunk].astype(np.float32)
        x = x - x.mean(axis=1, keepdims=True)
        x = np.concatenate([x[:, :1] * (1 - config.PREEMPHASIS),
                            x[:, 1:] - config.PREEMPHASIS * x[:, :-1]], axis=1)
        power = np.abs(np.fft.rfft(x * _WINDOW, n=config.N_FFT, axis=1)) ** 2
        out[start:start + chunk] = np.log(np.maximum(power.astype(np.float32) @ _MEL_FILTERS.T, _LOG_FLOOR))
    return out


def frame_labels(n_frames, events):
    """1 for frames that are >= LABEL_OVERLAP covered by events (seconds), or
    that hold >= LABEL_OVERLAP of an event shorter than a frame."""
    labels = np.zeros(n_frames, dtype=bool)
    covered = np.zeros(n_frames, dtype=np.float64)
    frame_start = np.arange(n_frames) * config.HOP_LENGTH
    for start, end in events:
        start, end = start * config.SAMPLE_RATE, end * config.SAMPLE_RATE
        first = max(0, int((start - config.WIN_LENGTH) // config.HOP_LENGTH))
        last = min(n_frames, int(end // config.HOP_LENGTH) + 1)
        if first >= last:
            continue
        begins = frame_start[first:last]
        overlap = np.clip(np.minimum(end, begins + config.WIN_LENGTH) - np.maximum(start, begins), 0, None)
        covered[first:last] += overlap
        if end - start < config.WIN_LENGTH:
            labels[first:last] |= overlap >= config.LABEL_OVERLAP * (end - start)
    labels |= covered >= config.LABEL_OVERLAP * config.WIN_LENGTH
    return labels.astype(np.uint8)


# A frame's label stands for the 10 ms cell at the centre of its 25 ms
# window: with the 50% rule, a frame is positive exactly when its centre
# lies inside the event, so these cells tile the event without the 7.5 ms
# overhang the full windows would add on each side.
_CELL_OFFSET = (config.WIN_LENGTH - config.HOP_LENGTH) // 2


def frames_to_sample_mask(frame_positive, n_samples):
    """Per-sample bool mask of the frames predicted (or labelled) positive."""
    mask = np.zeros(n_samples, dtype=bool)
    cells = np.repeat(np.asarray(frame_positive, dtype=bool), config.HOP_LENGTH)[:max(0, n_samples - _CELL_OFFSET)]
    mask[_CELL_OFFSET:_CELL_OFFSET + len(cells)] = cells
    return mask


def events_to_sample_mask(events, n_samples):
    mask = np.zeros(n_samples, dtype=bool)
    for start, end in events:
        mask[max(0, int(round(start * config.SAMPLE_RATE))):max(0, int(round(end * config.SAMPLE_RATE)))] = True
    return mask


def runs(mask):
    """[(start, end_exclusive)] of each True run."""
    padded = np.concatenate([[0], np.asarray(mask, dtype=np.int8), [0]])
    edges = np.flatnonzero(np.diff(padded))
    return list(zip(edges[::2], edges[1::2]))


def frames_to_events(frame_positive):
    """[(start_sec, end_sec)] of each run of positive frames."""
    return [((a * config.HOP_LENGTH + _CELL_OFFSET) / config.SAMPLE_RATE,
             (b * config.HOP_LENGTH + _CELL_OFFSET) / config.SAMPLE_RATE) for a, b in runs(frame_positive)]
