"""
build_dataset.py  -  synthetic bowel sound dataset, v1.1 (synthetic noise)

Each window: 2 s noise background + 0..k non-overlapping bowel sound events
generated with bowel_sound_model_3 (v3.0, unchanged).

Output (Kaggle-style: one WAV + one CSV per window):
  <out>/audio/<id>.wav    noisy mix, 44.1 kHz 24-bit   (model input)
  <out>/audio/<id>.csv    start,end,category  (seconds; header-only if empty)
  <out>/clean/<id>.wav    events only, same scale       (denoising target)
  <out>/noise/<id>.wav    background only, same scale
  <out>/clips.csv         one row per window (split, counts, noise settings)
  <out>/events.csv        one row per event (+ SNR and generator parameters)
  <out>/config.json       builder + model settings

Design rules (see chat / design doc):
  * Background is made the same way for every window, empty or not, and its
    level is drawn independently of content. No per-window normalisation.
  * Each event's level is set by its own SNR, measured in the bowel sound
    band (80-2000 Hz) so that low-frequency rumble does not count as noise:
        SNR = in-band mean power over the event region
              / in-band mean power of the background
  * Levels follow the Kaggle bowel sound dataset (v1.1): most background
    power is rumble below 20 Hz, and the in-band SNR is spread around 6 dB.
  * Proportions: realistic SB-dominated mix, with a FLOOR for rare types
    (option b). Rare types are oversampled; report this.
  * Split 70/15/15, stratified by the rarest type in each window.
"""

import argparse
import json
import os
from dataclasses import dataclass, asdict, field

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt, sosfiltfilt

from bowel_sound_model_3 import (MODEL_VERSION, SynthConfig, generate_clip)

BUILDER_VERSION = "1.1"


@dataclass
class BuildConfig:
    n_windows: int = 1500
    fs: int = 44100
    win_len: float = 2.0
    seed: int = 2026

    # window composition
    empty_frac: float = 0.20          # windows with no bowel sound (placeholder; set from Kaggle)
    sb_lambda: float = 4.0            # extra SBs per window ~ Poisson; ~4 BS / 2 s as in Kaggle
    rare_floor: dict = field(default_factory=lambda: {"MB": 100, "CRS": 100, "HS": 100})
    min_gap: float = 0.010            # minimum silence between events (s)
    edge_margin: float = 0.005        # events stay inside the window

    # levels, measured on the Kaggle dataset (in-band event SNR there:
    # 5% / 25% / 50% / 75% / 95% = -9 / 1 / 6.5 / 13 / 26 dB)
    bg_dbfs_range: tuple = (-42.0, -32.0)   # background RMS, dBFS (full band, rumble included)
    snr_band: tuple = (80.0, 2000.0)        # band the SNR is measured in (Hz)
    snr_db_range: tuple = (-14.0, 33.0)     # per-event in-band SNR, triangular over this range
    snr_db_mode: float = 3.0                # ... peaking here; None = uniform
    peak_limit: float = 0.98                # events are turned down if the mix would clip

    # Rumble below ~20 Hz, in dB above all other background components
    # together. In Kaggle recordings without bowel sounds the 80-2000 Hz band
    # holds a median of -26 dB of the background power (5-95%: -37 to -4 dB).
    rumble_db_range: tuple = (8.0, 35.0)

    # other background components: level (dB) relative to the coloured-noise bed
    heart_db_range: tuple = (-10.0, 6.0)
    breath_db_range: tuple = (-15.0, 0.0)
    p_transient: float = 0.35               # chance of movement/rub transients in a window
    transient_db_range: tuple = (0.0, 15.0)

    splits: tuple = (("train", 0.70), ("val", 0.15), ("test", 0.15))


# ---------------------------------------------------------------------
# Background noise (synthetic, v1.1)
# ---------------------------------------------------------------------
def _unit(x):
    r = np.sqrt(np.mean(x ** 2))
    return x / r if r > 0 else x


def colored_noise(n, fs, alpha, rng):
    """1/f^alpha noise via spectral shaping (alpha=1 pink, 2 brown)."""
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / fs)
    f[0] = f[1]
    X *= f ** (-alpha / 2)
    X[f > 8000] *= 0.1                    # mild sensor roll-off
    return _unit(np.fft.irfft(X, n))


def rumble(n, fs, rng, corner=15.0, slope=5.0):
    """Sensor / body rumble: noise that is flat up to `corner` Hz and falls
    as f^-slope (power) above it, as in the Kaggle recordings."""
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / fs)
    X *= np.maximum(f / corner, 1.0) ** (-slope / 2)
    X[0] = 0.0
    return _unit(np.fft.irfft(X, n))


def band_power(x, fs, band, n_samples=None):
    """Mean power of x within band (Hz), over its first n_samples (default: all)."""
    sos = butter(4, band, btype="band", fs=fs, output="sos")
    return np.mean(sosfiltfilt(sos, x)[:n_samples] ** 2)


def heartbeat(n, fs, rng):
    """S1/S2 low-frequency thumps at 50-100 bpm with small timing jitter."""
    x = np.zeros(n)
    period = 60.0 / rng.uniform(50, 100)
    t = rng.uniform(0, period)
    while t < n / fs:
        for delay, amp in ((0.0, 1.0), (rng.uniform(0.28, 0.36), rng.uniform(0.4, 0.8))):
            t0 = t + delay
            f = rng.uniform(30, 120)
            dur = rng.uniform(0.06, 0.12)
            tt = np.arange(int(dur * fs)) / fs
            burst = amp * np.sin(2 * np.pi * f * tt) * np.exp(-tt / (dur / 4)) * (1 - np.exp(-tt / 0.004))
            i0 = int(t0 * fs)
            seg = burst[: max(0, min(len(burst), n - i0))]
            x[i0:i0 + len(seg)] += seg
        t += period * (1 + rng.normal(0, 0.03))
    return _unit(x)


def breathing(n, fs, rng):
    """Band-limited noise with slow amplitude modulation (3-5 s cycle)."""
    sos = butter(2, [80, 600], btype="band", fs=fs, output="sos")
    noise = sosfilt(sos, rng.standard_normal(n))
    t = np.arange(n) / fs
    am = 0.3 + 0.7 * (0.5 + 0.5 * np.sin(2 * np.pi * t / rng.uniform(3, 5) + rng.uniform(0, 2 * np.pi)))
    return _unit(noise * am)


def transients(n, fs, rng):
    """Movement / rubbing: short broadband bursts or slow swells. Never annotated,
    so they act as hard negatives for the detector."""
    x = np.zeros(n)
    for _ in range(rng.integers(1, 3)):
        dur = rng.uniform(0.03, 0.4)
        m = int(dur * fs)
        lo = rng.uniform(80, 300)
        sos = butter(2, [lo, rng.uniform(1500, 4000)], btype="band", fs=fs, output="sos")
        b = sosfilt(sos, rng.standard_normal(m))
        tt = np.arange(m) / fs
        if rng.uniform() < 0.5:   # burst: fast attack, slower decay
            env = (1 - np.exp(-tt / 0.003)) * np.exp(-tt / (dur / 3))
        else:                     # swell
            env = np.sin(np.pi * tt / dur) ** 2
        i0 = rng.integers(0, max(1, n - m))
        x[i0:i0 + m] += b * env
    return _unit(x)


def make_background(n, fs, cfg, rng):
    alpha = rng.uniform(0.5, 2.0)
    parts = {"color": colored_noise(n, fs, alpha, rng)}
    g = {"color": 0.0,
         "heart": rng.uniform(*cfg.heart_db_range),
         "breath": rng.uniform(*cfg.breath_db_range)}
    parts["heart"] = heartbeat(n, fs, rng)
    parts["breath"] = breathing(n, fs, rng)
    has_tr = rng.uniform() < cfg.p_transient
    if has_tr:
        g["transient"] = rng.uniform(*cfg.transient_db_range)
        parts["transient"] = transients(n, fs, rng)
    bg = sum(parts[k] * 10 ** (g[k] / 20) for k in parts)
    rumble_db = rng.uniform(*cfg.rumble_db_range)
    bg = _unit(bg) + rumble(n, fs, rng) * 10 ** (rumble_db / 20)
    bg_dbfs = rng.uniform(*cfg.bg_dbfs_range)
    bg = _unit(bg) * 10 ** (bg_dbfs / 20)
    info = {"bg_dbfs": bg_dbfs, "rumble_db": rumble_db, "noise_alpha": alpha, "heart_db": g["heart"],
            "breath_db": g["breath"], "transient_db": g.get("transient", np.nan),
            "has_transient": has_tr}
    return bg, info


# ---------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------
def make_event(cls, seed, synth_cfg, fs):
    """Generate one event with model v3.0 and cut it out of its 2 s clip.
    Returns (segment, annotated_duration, meta). The segment keeps a short
    decay tail after the annotated end (end = last IWC onset + Td)."""
    x, m = generate_clip(cls, cfg=synth_cfg, seed=seed)
    i0 = int(round(m["event_onset"] * fs))
    i1 = min(len(x), int(round((m["event_offset"] + 2 * m["Td"]) * fs)))
    return x[i0:i1], m["event_duration"], m


def draw_snr(cfg, rng):
    """Per-event in-band SNR (dB): triangular around snr_db_mode, or uniform."""
    lo, hi = cfg.snr_db_range
    if cfg.snr_db_mode is None:
        return rng.uniform(lo, hi)
    return rng.triangular(lo, min(max(cfg.snr_db_mode, lo), hi), hi)


def place(intervals, dur, seg_len, n, fs, cfg, rng, tries=60):
    """Random non-overlapping start time (s) for an event, or None."""
    lo = cfg.edge_margin
    hi = n / fs - seg_len / fs - cfg.edge_margin
    if hi <= lo:
        return None
    for _ in range(tries):
        s = rng.uniform(lo, hi)
        e = s + dur
        if all(e + cfg.min_gap <= a or s >= b + cfg.min_gap for a, b in intervals):
            return s
    return None


# ---------------------------------------------------------------------
# Plan, split and build
# ---------------------------------------------------------------------
RANK = {"none": 0, "SB": 1, "MB": 2, "CRS": 3, "HS": 4}


def plan_windows(cfg, rng):
    """Decide each window's content before generating audio."""
    n_empty = int(round(cfg.empty_frac * cfg.n_windows))
    rare = [c for c, k in cfg.rare_floor.items() for _ in range(k)]
    n_rest = cfg.n_windows - n_empty - len(rare)
    if n_rest < 0:
        raise ValueError("Too many rare events / empty windows for n_windows.")
    plans = [[] for _ in range(n_empty)]
    plans += [[c] + ["SB"] * rng.poisson(cfg.sb_lambda) for c in rare]
    plans += [["SB"] * (1 + rng.poisson(cfg.sb_lambda)) for _ in range(n_rest)]
    rng.shuffle(plans)
    return plans


def assign_splits(plans, cfg, rng):
    strata = {}
    for i, p in enumerate(plans):
        key = max(p, key=lambda c: RANK[c]) if p else "none"
        strata.setdefault(key, []).append(i)
    split = [None] * len(plans)
    for idx in strata.values():
        idx = list(rng.permutation(idx))
        start = 0
        for k, (name, frac) in enumerate(cfg.splits):
            stop = len(idx) if k == len(cfg.splits) - 1 else start + int(round(frac * len(idx)))
            for i in idx[start:stop]:
                split[i] = name
            start = stop
    return split


def build(out_dir, cfg=None, synth_cfg=None, limit=None):
    cfg = cfg or BuildConfig()
    synth_cfg = synth_cfg or SynthConfig(fs=cfg.fs)
    fs, n = cfg.fs, int(round(cfg.win_len * cfg.fs))
    rng = np.random.default_rng(cfg.seed)
    plans = plan_windows(cfg, rng)
    splits = assign_splits(plans, cfg, rng)
    for d in ("audio", "clean", "noise"):
        os.makedirs(os.path.join(out_dir, d), exist_ok=True)

    clip_rows, event_rows = [], []
    for w, (plan, split) in enumerate(zip(plans, splits)):
        if limit is not None and w >= limit:
            break
        wid = f"bs_{w:05d}"
        wrng = np.random.default_rng([cfg.seed, w])
        bg, ninfo = make_background(n, fs, cfg, wrng)
        p_bg = band_power(bg, fs, cfg.snr_band)

        clean = np.zeros(n)
        intervals, events = [], []
        # long / rare events first, then SBs
        for cls in sorted(plan, key=lambda c: -RANK[c]):
            seg, dur, m = make_event(cls, int(wrng.integers(2**31)), synth_cfg, fs)
            s = place(intervals, dur, len(seg), n, fs, cfg, wrng)
            if s is None:
                continue                         # no room: drop (only SBs in practice)
            snr = draw_snr(cfg, wrng)
            p_event = band_power(seg, fs, cfg.snr_band, n_samples=int(round(dur * fs)))
            gain = np.sqrt(p_bg * 10 ** (snr / 10) / p_event)
            i0 = int(round(s * fs))
            clean[i0:i0 + len(seg)] += gain * seg
            intervals.append((s, s + dur))
            events.append({"start": s, "end": s + dur, "category": cls, "snr_db": snr,
                           "gain": gain, "n_iwc": m["n_iwc"], "cit_ratio": m["cit_ratio_actual"],
                           "pulse_rate": m["pulse_rate"], "f0": m["f0"], "Td": m["Td"],
                           "event_seed": m["seed"]})

        # clip guard: turn EVENTS down (never the background) if the mix would clip
        mix = clean + bg
        pk = np.max(np.abs(mix))
        if pk > cfg.peak_limit and np.max(np.abs(clean)) > 0:
            lo_, hi_ = 0.0, 1.0
            for _ in range(30):
                mid = (lo_ + hi_) / 2
                if np.max(np.abs(mid * clean + bg)) > cfg.peak_limit:
                    hi_ = mid
                else:
                    lo_ = mid
            clean *= lo_
            for e in events:
                e["gain"] *= lo_
                e["snr_db"] += 20 * np.log10(lo_)
            mix = clean + bg

        events.sort(key=lambda e: e["start"])
        sf.write(os.path.join(out_dir, "audio", wid + ".wav"), mix, fs, subtype="PCM_24")
        sf.write(os.path.join(out_dir, "clean", wid + ".wav"), clean, fs, subtype="PCM_24")
        sf.write(os.path.join(out_dir, "noise", wid + ".wav"), bg, fs, subtype="PCM_24")
        with open(os.path.join(out_dir, "audio", wid + ".csv"), "w") as f:
            f.write("start,end,category\n")
            for e in events:
                f.write(f"{e['start']:.4f},{e['end']:.4f},{e['category']}\n")

        cats = [e["category"] for e in events]
        clip_rows.append({"file": wid, "split": split, "n_events": len(events),
                          **{f"n_{c}": cats.count(c) for c in ("SB", "MB", "CRS", "HS")},
                          "n_dropped": len(plan) - len(events), **ninfo})
        for e in events:
            event_rows.append({"file": wid, "split": split, **e})

    _write_csv(os.path.join(out_dir, "clips.csv"), clip_rows)
    _write_csv(os.path.join(out_dir, "events.csv"), event_rows)
    with open(os.path.join(out_dir, "config.json"), "w") as f:
        json.dump({"builder_version": BUILDER_VERSION, "model_version": MODEL_VERSION,
                   "build_config": asdict(cfg), "synth_config": asdict(synth_cfg),
                   "snr_definition": "event-region mean power / background mean power, "
                                     "both within snr_band",
                   "noise": "synthetic v1.1: rumble + coloured noise + heartbeat + breathing + transients"},
                  f, indent=2, default=str)
    return clip_rows, event_rows


def _write_csv(path, rows):
    if not rows:
        return
    keys = list(rows[0].keys())
    with open(path, "w") as f:
        f.write(",".join(keys) + "\n")
        for r in rows:
            f.write(",".join("" if (isinstance(r[k], float) and np.isnan(r[k])) else
                             (f"{r[k]:.6g}" if isinstance(r[k], float) else str(r[k]))
                             for k in keys) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bs_synth_v1")
    ap.add_argument("--n", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--limit", type=int, default=None, help="only write the first N windows")
    a = ap.parse_args()
    clips, events = build(a.out, BuildConfig(n_windows=a.n, seed=a.seed), limit=a.limit)
    print(f"{len(clips)} windows, {len(events)} events -> {a.out}")
