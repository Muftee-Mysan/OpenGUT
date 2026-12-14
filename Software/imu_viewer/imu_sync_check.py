"""Check IMU / audio alignment with taps (test D).

Record with a few firm taps on the device near the start and again near the end
(2-3 taps, about half a second apart), then:

    python imu_sync_check.py REC/rec0012_2026-12-14_15-02-11.wav

It finds the matching _imu.csv, puts the IMU on the audio clock (imu_convert.py),
finds each tap's onset in the body microphone and in the accelerometer, pairs them,
and reports the offset (IMU minus audio) per tap and the drift between start and end.
Pass: every |offset| <= 20 ms.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfiltfilt

import imu_convert as conv

LIMIT_MS = 20.0
MIN_TAP_GAP_S = 0.2
PAIR_WINDOW_S = 0.15


def onsets(t: np.ndarray, x: np.ndarray, k: float, min_gap: float) -> np.ndarray:
    """Times where |x| first rises above k x (robust noise level), at least min_gap apart."""
    level = np.median(np.abs(x)) + 1e-12
    above = np.abs(x) > k * level / 0.6745
    idx = np.flatnonzero(above & ~np.concatenate([[False], above[:-1]]))
    out = []
    for i in idx:
        if not out or t[i] - out[-1] >= min_gap:
            out.append(t[i])
    return np.array(out)


def audio_taps(wav_path: str, k: float) -> tuple[np.ndarray, int]:
    rate, data = wavfile.read(wav_path)
    data = data.astype(float)
    body = data[:, 1] if data.ndim == 2 else data  # stereo: right = body mic
    sos = butter(4, [100, min(2000, rate / 2 - 1)], btype="band", fs=rate, output="sos")
    x = sosfiltfilt(sos, body)
    win = max(1, int(rate * 0.002))
    env = np.convolve(np.abs(x), np.ones(win) / win, mode="same")
    t = np.arange(len(env)) / rate
    return onsets(t, env, k, MIN_TAP_GAP_S), rate


def imu_taps(log: conv.ImuLog, fit: conv.ClockFit, k: float) -> np.ndarray:
    mask = log.kind == "a"
    t = conv.imu_to_audio_seconds(log, fit, log.ticks[mask])
    a = log.xyz[mask] * log.meta.get("accel_range_g", 4) / 32768.0
    jerk = np.linalg.norm(np.diff(a, axis=0), axis=1)  # taps are sharp: first difference
    # the onset sample is the one before the jump: report the midpoint of the step
    return onsets((t[1:] + t[:-1]) / 2.0, jerk, k, MIN_TAP_GAP_S)


def pair(audio: np.ndarray, imu: np.ndarray) -> list[tuple[float, float]]:
    pairs = []
    for ta in audio:
        if len(imu) == 0:
            break
        j = int(np.argmin(np.abs(imu - ta)))
        if abs(imu[j] - ta) <= PAIR_WINDOW_S:
            pairs.append((ta, imu[j]))
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wav")
    parser.add_argument("--imu", help="_imu.csv (default: next to the WAV)")
    parser.add_argument("--audio-k", type=float, default=12.0, help="audio threshold (x noise level)")
    parser.add_argument("--imu-k", type=float, default=12.0, help="accelerometer threshold (x noise level)")
    parser.add_argument("--json", help="save the result here")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    imu_path = args.imu or args.wav[:-4] + "_imu.csv"
    log = conv.read_log(imu_path)
    fit = conv.fit_clocks(log)
    print(conv.report(log, fit))

    ta, rate = audio_taps(args.wav, args.audio_k)
    ti = imu_taps(log, fit, args.imu_k)
    pairs = pair(ta, ti)
    print(f"\ntaps found: audio {len(ta)}, IMU {len(ti)}, paired {len(pairs)}")
    if not pairs:
        print("no taps matched: tap harder, or adjust --audio-k / --imu-k")
        sys.exit(2)

    offsets = np.array([(i - a) * 1e3 for a, i in pairs])
    times = np.array([a for a, _ in pairs])
    for (a, i), off in zip(pairs, offsets):
        print(f"  tap at {a:8.3f} s   IMU {i:8.3f} s   offset {off:+7.1f} ms")
    passed = bool(np.all(np.abs(offsets) <= LIMIT_MS))
    result = {"pairs": len(pairs), "offset_ms": offsets.tolist(), "tap_s": times.tolist(),
              "max_abs_offset_ms": float(np.max(np.abs(offsets))), "passed": passed}
    if times[-1] - times[0] > 5.0:
        drift = np.polyfit(times, offsets, 1)[0]  # ms per s
        result["drift_ms_per_min"] = float(drift * 60.0)
        print(f"drift between first and last taps: {drift * 60.0:+.2f} ms/min")
    print(f"\nmax |offset| {result['max_abs_offset_ms']:.1f} ms (limit {LIMIT_MS:g} ms): {'PASS' if passed else 'FAIL'}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
