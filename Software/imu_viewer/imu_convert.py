"""Convert an OpenGUT <recording>_imu.csv (raw, device clocks) to physical units on the audio clock.

    python imu_convert.py REC/rec0012_..._imu.csv            # writes rec0012_..._imu_converted.csv
    python imu_convert.py REC/*_imu.csv --report             # just print the clock-fit report

Output: t_s,sensor,x,y,z with t_s = seconds from the WAV's first sample (sample n is at n / wav rate),
accel / gravity / linear_accel in g, gyro in deg/s, events with x = y = z = 0, accuracy rows with
x = BHI360 sensor id and y = accuracy 0-3. The file's '#' header is copied over.

How time is mapped (see Firmware/src/imu_log.h):
  * sync rows pair BHI360 time (1/64000 s) with nRF uptime (1/32768 s) at an interrupt edge;
    a straight-line fit gives uptime(bhi_ticks), removing offset and drift.
  * audio rows pair the number of audio frames recorded with the nRF uptime when that block
    arrived. Blocks can arrive late (the thread was busy), never early, so the fit is moved
    to the lower envelope of the points.
  * an IMU sample's audio frame = (uptime(bhi) - b_audio) / a_audio; t_s = frame / wav rate.
"""

from __future__ import annotations

import argparse
import csv
import glob
import os
import re
import sys
from dataclasses import dataclass, field

import numpy as np

SENSORS = {"a": "accel", "g": "gyro", "gr": "gravity", "la": "linear_accel",
           "am": "any_motion", "nm": "no_motion", "acc": "accuracy"}
ACCEL_LIKE = {"a", "gr", "la"}
AUDIO_LATE_PERCENTILE = 2.0  # lower envelope of the audio arrival times


@dataclass
class ImuLog:
    path: str
    header: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    ticks: np.ndarray = None        # data rows: unwrapped BHI360 ticks
    kind: np.ndarray = None         # short sensor names
    xyz: np.ndarray = None          # raw counts
    sync_bhi: np.ndarray = None     # 40-bit BHI360 ticks
    sync_up: np.ndarray = None      # nRF uptime ticks
    audio_frames: np.ndarray = None
    audio_up: np.ndarray = None


def _meta_from_header(lines: list[str]) -> dict:
    meta = {}
    text = " ".join(lines)
    for key in ("audio_rate_hz", "accel_range_g", "gyro_range_dps", "rate_hz", "gravity_rate_hz", "channels"):
        m = re.search(rf"{key}\s+(\d+)", text)
        if m:
            meta[key] = int(m.group(1))
    m = re.search(r"uptime = nRF uptime \(1/(\d+) s\)", text)
    meta["uptime_hz"] = int(m.group(1)) if m else 32768
    m = re.search(r"# wav (\S+?),", text)
    if m:
        meta["wav"] = m.group(1)
    m = re.search(r"axes ([-\d,]+)", text)
    if m:
        meta["axes"] = [int(v) for v in m.group(1).split(",")]
    meta["imu_unavailable"] = "imu unavailable" in text
    return meta


def read_log(path: str) -> ImuLog:
    log = ImuLog(path)
    ticks, kinds, xyz, sync, audio = [], [], [], [], []
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                log.header.append(line)
                continue
            parts = line.split(",")
            if len(parts) < 5 or parts[1] == "sensor":
                continue
            name = parts[1]
            try:
                if name == "sync":
                    sync.append((int(parts[0]), int(parts[2])))
                elif name == "audio":
                    audio.append((int(parts[2]), int(parts[3])))
                elif name in SENSORS:
                    ticks.append(int(parts[0]))
                    kinds.append(name)
                    xyz.append((int(parts[2]), int(parts[3]), int(parts[4])))
            except ValueError:
                continue  # a torn last line after a power cut
    log.meta = _meta_from_header(log.header)
    log.kind = np.array(kinds)
    log.xyz = np.array(xyz, dtype=float).reshape(-1, 3)
    s = np.array(sync, dtype=np.int64).reshape(-1, 2)
    a = np.array(audio, dtype=np.int64).reshape(-1, 2)
    log.sync_bhi, log.sync_up = s[:, 0], s[:, 1]
    log.audio_frames, log.audio_up = a[:, 0], a[:, 1]
    log.ticks = unwrap_ticks(np.array(ticks, dtype=np.int64), log.sync_bhi)
    return log


def unwrap_ticks(ticks32: np.ndarray, reference40: np.ndarray) -> np.ndarray:
    """Data rows carry the low 32 bits; restore the upper bits from the sync rows and continuity."""
    if len(ticks32) == 0:
        return ticks32
    wraps = np.concatenate([[0], np.cumsum(np.diff(ticks32) < -(1 << 31))]).astype(np.int64)
    full = ticks32 + (wraps << 32)
    if len(reference40):
        # the first sync row is within seconds of the first data row: pick the matching 2^32 page
        full = full + (int(round((int(reference40[0]) - int(full[0])) / float(1 << 32))) << 32)
    return full


@dataclass
class ClockFit:
    imu_slope: float     # uptime ticks per BHI360 tick
    imu_offset: float
    imu_resid_ms: float  # RMS residual of the sync points
    audio_slope: float   # uptime ticks per audio frame
    audio_offset: float
    audio_late_ms: float  # median lateness of audio blocks above the envelope
    audio_rate_hz: float  # audio frames per second on the nRF clock
    imu_ppm: float       # BHI360 clock vs nominal 64 kHz (+ = fast), measured against the nRF clock
    span_s: float


def fit_clocks(log: ImuLog) -> ClockFit:
    hz = log.meta["uptime_hz"]
    if len(log.sync_bhi) < 2 or len(log.audio_frames) < 2:
        raise ValueError(f"{os.path.basename(log.path)}: needs >= 2 sync and audio rows "
                         f"(have {len(log.sync_bhi)} and {len(log.audio_frames)})")
    b = log.sync_bhi.astype(float)
    u = log.sync_up.astype(float)
    b0, u0 = b[0], u[0]
    k_imu, c_imu = np.polyfit(b - b0, u - u0, 1)
    resid = (u - u0) - (k_imu * (b - b0) + c_imu)
    f = log.audio_frames.astype(float)
    ua = log.audio_up.astype(float)
    k_aud, c_aud = np.polyfit(f, ua - u0, 1)
    late = (ua - u0) - (k_aud * f + c_aud)
    envelope = np.percentile(late, AUDIO_LATE_PERCENTILE)
    c_aud += envelope
    late -= envelope
    nominal = hz / 64000.0
    return ClockFit(
        imu_slope=k_imu, imu_offset=u0 + c_imu - k_imu * b0, imu_resid_ms=float(np.sqrt(np.mean(resid ** 2)) / hz * 1e3),
        audio_slope=k_aud, audio_offset=u0 + c_aud, audio_late_ms=float(np.median(late) / hz * 1e3),
        audio_rate_hz=hz / k_aud, imu_ppm=(nominal / k_imu - 1.0) * 1e6,
        span_s=float((u[-1] - u[0]) / hz))


def imu_to_audio_seconds(log: ImuLog, fit: ClockFit, bhi_ticks: np.ndarray) -> np.ndarray:
    uptime = fit.imu_slope * bhi_ticks.astype(float) + fit.imu_offset
    frames = (uptime - fit.audio_offset) / fit.audio_slope
    return frames / float(log.meta.get("audio_rate_hz", 16000))


def convert(log: ImuLog, fit: ClockFit) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = imu_to_audio_seconds(log, fit, log.ticks)
    values = log.xyz.copy()
    a_scale = log.meta.get("accel_range_g", 4) / 32768.0
    g_scale = log.meta.get("gyro_range_dps", 250) / 32768.0
    accel = np.isin(log.kind, list(ACCEL_LIKE))
    gyro = log.kind == "g"
    values[accel] *= a_scale
    values[gyro] *= g_scale
    return t, np.array([SENSORS[k] for k in log.kind]), values


def report(log: ImuLog, fit: ClockFit) -> str:
    counts = {SENSORS[k]: int(np.sum(log.kind == k)) for k in SENSORS if np.any(log.kind == k)}
    lines = [
        f"{os.path.basename(log.path)}: {fit.span_s:.1f} s, rows {counts}",
        f"  BHI360 clock {fit.imu_ppm:+.0f} ppm vs nominal (+ = fast; nRF reference), sync fit RMS {fit.imu_resid_ms:.3f} ms "
        f"over {len(log.sync_bhi)} points",
        f"  audio {fit.audio_rate_hz:.2f} frames/s on the nRF clock (WAV header {log.meta.get('audio_rate_hz')}), "
        f"blocks arrive {fit.audio_late_ms:.2f} ms late (median) over {len(log.audio_frames)} points",
    ]
    for name, k in (("accel", "a"), ("gyro", "g"), ("gravity", "gr")):
        tk = log.ticks[log.kind == k]
        if len(tk) > 2:
            gaps = np.diff(tk) / 64000.0
            lines.append(f"  {name}: {1.0 / np.median(gaps):.2f} Hz, longest gap {gaps.max() * 1e3:.1f} ms")
    return "\n".join(lines)


def write_converted(log: ImuLog, fit: ClockFit, out_path: str):
    t, names, values = convert(log, fit)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        for line in log.header:
            f.write(line + "\n")
        f.write(f"# converted by imu_convert.py: t_s on the audio clock (sample n = n / "
                f"{log.meta.get('audio_rate_hz')} s); accel/gravity/linear_accel in g, gyro in deg/s\n")
        w = csv.writer(f)
        w.writerow(["t_s", "sensor", "x", "y", "z"])
        for ti, n, (x, y, z) in zip(t, names, values):
            if n in ("accel", "gyro", "gravity", "linear_accel"):
                w.writerow([f"{ti:.5f}", n, f"{x:.6g}", f"{y:.6g}", f"{z:.6g}"])
            else:
                w.writerow([f"{ti:.5f}", n, int(x), int(y), int(z)])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", help="_imu.csv files (wildcards allowed)")
    parser.add_argument("--report", action="store_true", help="only print the clock-fit report")
    parser.add_argument("-o", "--out-dir", help="folder for converted files (default: next to each input)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    paths = [p for pattern in args.files for p in (glob.glob(pattern) or [pattern])]
    status = 0
    for path in paths:
        if path.endswith("_imu_converted.csv"):
            continue
        try:
            log = read_log(path)
            if log.meta.get("imu_unavailable"):
                print(f"{os.path.basename(path)}: IMU was unavailable for this recording (see its header)")
                status = 1
                continue
            fit = fit_clocks(log)
        except (OSError, ValueError) as exc:
            print(f"{path}: {exc}")
            status = 1
            continue
        print(report(log, fit))
        if not args.report:
            out = os.path.join(args.out_dir or os.path.dirname(path) or ".",
                               os.path.basename(path)[:-4] + "_converted.csv")
            write_converted(log, fit, out)
            print(f"  -> {out}")
    sys.exit(status)


if __name__ == "__main__":
    main()
