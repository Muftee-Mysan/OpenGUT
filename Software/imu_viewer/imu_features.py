"""Time- and frequency-domain features of IMU signals.

Plain numpy/scipy so the same definitions can be checked offline (CSV) and
later ported to the firmware once we know which features matter.
"""

from __future__ import annotations

import numpy as np
from scipy import signal, stats

# Frequency bands (Hz) for band power: posture/slow movement, walking, tremor, vibration.
BANDS_HZ = ((0.1, 1.0), (1.0, 3.0), (3.0, 10.0), (10.0, None))

TIME_FEATURES = ("mean", "std", "rms", "min", "max", "p2p", "skew", "kurtosis", "zcr_hz")
FREQ_FEATURES = (
    "dom_freq_hz",
    "dom_power",
    "centroid_hz",
    "bandwidth_hz",
    "edge95_hz",
    "entropy",
    "total_power",
) + tuple(f"band_{lo:g}_{'nyq' if hi is None else f'{hi:g}'}" for lo, hi in BANDS_HZ)


def time_features(x: np.ndarray, fs: float) -> dict[str, float]:
    x = np.asarray(x, dtype=float)
    if x.size < 2:
        return {name: np.nan for name in TIME_FEATURES}
    centred = x - x.mean()
    crossings = np.count_nonzero(np.diff(np.signbit(centred)))
    return {
        "mean": x.mean(),
        "std": x.std(ddof=0),
        "rms": np.sqrt(np.mean(x**2)),
        "min": x.min(),
        "max": x.max(),
        "p2p": np.ptp(x),
        "skew": float(stats.skew(x)) if x.std() > 0 else 0.0,
        "kurtosis": float(stats.kurtosis(x)) if x.std() > 0 else 0.0,
        "zcr_hz": crossings * fs / (x.size - 1),
    }


def psd(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """Welch power spectral density (mean removed), units²/Hz.

    Segments of half the window (3 segments, 50 % overlap): frequency resolution
    is 2 / window seconds, e.g. 0.4 Hz for a 5 s window.
    """
    x = np.asarray(x, dtype=float)
    nperseg = int(min(x.size, max(16, x.size // 2)))
    return signal.welch(x, fs=fs, nperseg=nperseg, detrend="constant", scaling="density")


def freq_features(x: np.ndarray, fs: float) -> dict[str, float]:
    if np.asarray(x).size < 16 or fs <= 0:
        return {name: np.nan for name in FREQ_FEATURES}
    f, p = psd(x, fs)
    df = f[1] - f[0]
    keep = f > 0  # DC is removed by detrending; skip it
    f, p = f[keep], p[keep]
    total = p.sum() * df
    out: dict[str, float] = {name: np.nan for name in FREQ_FEATURES}
    out["total_power"] = total
    if total <= 0:
        for name in FREQ_FEATURES[-len(BANDS_HZ):]:
            out[name] = 0.0
        return out
    peak = int(np.argmax(p))
    norm = p / p.sum()
    centroid = float(np.sum(f * norm))
    cumulative = np.cumsum(p) / p.sum()
    out.update(
        dom_freq_hz=f[peak],
        dom_power=p[peak],
        centroid_hz=centroid,
        bandwidth_hz=float(np.sqrt(np.sum(((f - centroid) ** 2) * norm))),
        edge95_hz=float(f[np.searchsorted(cumulative, 0.95)]),
        entropy=float(-np.sum(norm * np.log2(norm + 1e-20)) / np.log2(norm.size)),
    )
    nyquist = fs / 2
    for (lo, hi), name in zip(BANDS_HZ, FREQ_FEATURES[-len(BANDS_HZ):]):
        hi_edge = nyquist if hi is None else min(hi, nyquist)
        band = (f >= lo) & (f < hi_edge)
        out[name] = p[band].sum() * df if band.any() else 0.0
    return out


def all_features(x: np.ndarray, fs: float) -> dict[str, float]:
    return {**time_features(x, fs), **freq_features(x, fs)}
