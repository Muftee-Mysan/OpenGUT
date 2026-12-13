"""
Finds bowel sounds (BS) in device recordings from the signal, checks each
one with the board's FISC-net model (the model gate), and sorts them into
the types of Du et al., "Bowel Sounds
Identification and Migrating Motor Complex Detection with Low-Cost
Piezoelectric Acoustic Sensing Device", Sensors 2018, 18, 4240:

  SB   single burst      one short pulse, 10-30 ms (25-75 %: 26-42 ms), and
                         no other burst within 100 ms on either side
  MB   multiple bursts   a train of SB-like pulses with clear silent gaps
                         between them, 40-1500 ms in all
  CRS  continuous random continuous sound without silent gaps and without
       sound             harmonics, 200-4000 ms (some longer)
  HS   harmonic sound    whistling: harmonics of a low fundamental (~200 Hz),
                         50-1500 ms
  CS   combination       one event mixing the above (e.g. CRS then HS)
  UNC  unclassified      continuous, not harmonic, 60-200 ms: too long for an
                         SB, too short for a CRS (no class in the paper)
Paper, 10 fasting participants: SB 87.8 %, MB 7.8 %, CRS 3.5 %, HS 0.9 %
(CS not counted); 0.04-0.7 BS per second; one participant 7 BS/min fasting
and 46 BS/min after a meal (lower abdomen).

Stereo files from the device: right = body microphone, left = ambient.

Detection:
  1. band-pass 100-1500 Hz; level (dB) every 2.5 ms over 5 ms windows
  2. a pulse is a run above the threshold, extended down to 6 dB below it;
     dips shorter than 10 ms are bridged, longer ones are silent gaps;
     pulses shorter than --min-pulse (clicks) are dropped
  3. pulses less than 100 ms apart form one event (the SB rule above)
  4. threshold: with --reference (a recording with the device on still skin
     away from the abdomen, e.g. thigh.wav, same session and gain), that
     recording's 99th-percentile level + --margin dB. Without it (adaptive),
     --bg-margin dB (default 10) above the running background: the
     --bg-pct percentile (default 20) of the level over the last --bg-window
     s (default 5), never below --bg-floor dB if given. This follows each
     recording's own gain and background, so no same-session reference is
     needed; a longer window (20-30 s) keeps long events (CRS) from raising
     the background under themselves
  5. rejected: events with a raw sample on either microphone at --clip-level
     of full scale or more, within 20 ms (clipped: a knock on the device or
     handling; bowel sounds peak far lower, and clipping adds false harmonics);
     events during which the ambient microphone is --ambient-db or
     more above its background for 30 % of the time or more (outside sound);
     events up to 100 ms that coincide with a click of --click-db dB on the
     ambient microphone at 1-6 kHz (typing, tapping: they reach the body
     microphone through the body); events longer than --max-dur s (movement);
     events during which the FISC-net model's frame score (model_scores.py)
     never reaches --model-thr ("model": the model does not hear a BS
     there; on the device 96 % of gut events reach 0.8, but only 44 % of
     table-vibration events). --model-thr -1 switches the model off
  6. harmonic test, pulses longer than --sb-max: the pulse's spectrum is
     divided by the recording's average spectrum (this removes the sensor's
     ~360 Hz resonance) and searched for a fundamental of 150-400 Hz whose
     harmonics (at least 3 within 80-1500 Hz) stand --harmonic-db dB above
     the troughs half-way between them

Limits of this device: the body microphone records well only up to ~500 Hz
(-12 dB at 500 Hz, -31 dB at 1 kHz, nothing above ~1.4 kHz) and its
resonance (~360 Hz on the abdomen) colours every sound. Durations and gaps
(SB, MB, CRS) are measured reliably; harmonics above ~1 kHz are lost, so HS
may be missed; the paper's spectral features are not comparable. Listen to
the <name>_<TYPE>.wav files to check the classes.

Outputs in --out, per recording:
  <name>_bs_events.csv    every event: times, pulses, type, f0, rejection
  <name>_<TYPE>.wav       up to --max-listen kept events of each type, one
                          after another (each scaled to the same loudness)
  <name>_timeline.csv/png events of each type and the sound index (sum of
                          absolute amplitude of the kept events) per --bin s
and summary.csv with one row per recording.

Usage (from this folder):
    ../FISC-net/fisc-net/bin/python classify_bs.py ../FISC-net-SP-device/data/gut.wav ../FISC-net-SP-device/data/rec0048_*.wav --reference ../FISC-net-SP-device/data/thigh.wav
    ../FISC-net/fisc-net/bin/python classify_bs.py ../FISC-net-SP-device/data/rec0048_*.wav --reference ../FISC-net-SP-device/data/thigh.wav --bin 180
"""

import argparse
import csv
import os
import sys

import numpy as np
import soundfile as sf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.ndimage import percentile_filter
from scipy.signal import butter, resample_poly, sosfiltfilt, welch

# the model gate (model_scores.py) and its model live with the device model
DEVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "FISC-net-SP-device"))
if DEVICE_DIR not in sys.path:
    sys.path.append(DEVICE_DIR)
import model_scores as ms  # noqa: E402  (FISC-net-SP-device/model_scores.py)

SR = 16000
HOP = 40                        # 2.5 ms
WIN = 80                        # 5 ms
FPS = SR // HOP                 # frames per second
BAND = (100, 1500)
TYPES = ["SB", "MB", "CRS", "HS", "CS", "UNC"]
COLORS = {"SB": "tab:blue", "MB": "tab:orange", "CRS": "tab:green", "HS": "tab:red", "CS": "tab:purple",
          "UNC": "tab:gray"}
PAPER = {"SB": 87.8, "MB": 7.8, "CRS": 3.5, "HS": 0.9}

# harmonic search grid: fundamentals 150-400 Hz (the paper: "around 200 Hz";
# lower ones put harmonics so close together that any spectrum matches some),
# first 6 harmonics (+-2 bins), each compared with the dips half an f0 below and
# above it (comparing with one side only made any falling spectrum look harmonic)
NFFT = 8192
_F = np.fft.rfftfreq(NFFT, 1 / SR)
_F0 = np.arange(150, 402, 2.0)
_HF = _F0[:, None] * np.arange(1, 7)[None, :]
_LO, _HI = _HF - _F0[:, None] / 2, _HF + _F0[:, None] / 2
_VALID = (_LO >= 80) & (_HI <= BAND[1])


def _bins(f):
    return np.clip(np.round(f / (SR / NFFT)).astype(int)[..., None] + np.arange(-2, 3), 0, len(_F) - 1)


_IDX, _LIDX, _HIDX = _bins(_HF), _bins(_LO), _bins(_HI)
_BAND = (_F >= 80) & (_F <= BAND[1])


def load(path):
    """Body and ambient (None for mono) at 16 kHz."""
    y, sr = sf.read(path, always_2d=True)
    if sr != SR:
        g = np.gcd(sr, SR)
        y = resample_poly(y, SR // g, sr // g, axis=0)
    return (y[:, 1], y[:, 0]) if y.shape[1] > 1 else (y[:, 0], None)


def bandpass(x, band=BAND):
    return sosfiltfilt(butter(4, band, btype="bandpass", fs=SR, output="sos"), x)


def level_db(x):
    """Level (dB) of band-passed x over 5 ms windows centred every 2.5 ms."""
    c = np.concatenate([[0.0], np.cumsum(np.pad(x, (WIN // 2, WIN)) ** 2)])
    i = np.arange(len(x) // HOP) * HOP
    return 10 * np.log10((c[i + WIN] - c[i]) / WIN + 1e-14)


def running_pct(level, pct, seconds=5.0):
    # decimate so the window spans ~500 points (step 4 up to 5 s, as before):
    # long windows stay fast and the background changes slowly anyway
    step = max(4, int(round(seconds * FPS / 500)))
    coarse = level[::step]
    bg = percentile_filter(coarse, pct, size=int(seconds * FPS / step) | 1, mode="nearest")
    return np.repeat(bg, step)[:len(level)]


def adaptive_threshold(level, args):
    """Running background (--bg-pct percentile over --bg-window s) + --bg-margin
    dB, never below --bg-floor dB if given."""
    thr = running_pct(level, args.bg_pct, args.bg_window) + args.bg_margin
    if args.bg_floor is not None:
        thr = np.maximum(thr, args.bg_floor)
    return thr


def runs(mask):
    padded = np.concatenate([[0], np.asarray(mask, dtype=np.int8), [0]])
    edges = np.flatnonzero(np.diff(padded))
    return list(zip(edges[::2], edges[1::2]))


def find_pulses(level, thr):
    """Runs above thr - 6 dB that reach thr; dips under 10 ms bridged."""
    above = level >= thr - 6
    for s, e in runs(~above):
        if 0 < s and e < len(above) and e - s < int(0.010 * FPS):
            above[s:e] = True
    return [(s, e) for s, e in runs(above) if (level[s:e] >= thr[s:e]).any()]


def group(pulses, max_gap):
    events = []
    for p in pulses:
        if events and p[0] - events[-1][-1][1] < max_gap:
            events[-1].append(p)
        else:
            events.append([p])
    return events


def harmonic(segment, response_db, min_db):
    """(is harmonic, f0 Hz, score dB) of a pulse, after removing the
    recording's average spectrum."""
    # average short frames (32 ms, 64 ms for events >= 0.25 s): a single raw spectrum of a
    # short noisy event has +-5 dB random peaks, and some f0 always fits them (white noise
    # of 70-400 ms was called harmonic 60-100% of the time); averaged, noise stays under 1%
    nper = min(len(segment), 512 if len(segment) < 0.25 * SR else 1024)
    _, p = welch(segment, SR, window="hann", nperseg=nper, noverlap=nper // 2, nfft=NFFT)
    s = 10 * np.log10(p + 1e-20) - response_db
    contrast = s[_IDX].max(axis=-1) - (s[_LIDX].mean(axis=-1) + s[_HIDX].mean(axis=-1)) / 2
    contrast = np.where(_VALID, contrast, np.nan)
    score = np.nanmean(contrast, axis=1)
    # at least 3 harmonics standing out; short pulses (< 100 ms) need 2 dB more
    # (keeps random noise under ~0.5% for every length while harmonic tones pass)
    strong = (np.nan_to_num(contrast, nan=-np.inf) >= min_db / 2).sum(axis=1)
    score = np.where(strong >= 3, score, -np.inf)
    if len(segment) < 0.1 * SR:
        min_db += 2
    i = int(np.argmax(score))
    return bool(score[i] >= min_db), float(_F0[i]), float(score[i])


def classify(event, x, response_db, args):
    """Type of an event (list of pulses) and its f0 / harmonic score."""
    kinds, f0, best = [], float("nan"), float("nan")
    for s, e in event:
        if (e - s) / FPS <= args.sb_max:
            kinds.append("burst")
            continue
        is_h, f, score = harmonic(x[s * HOP:e * HOP], response_db, args.harmonic_db)
        kinds.append("harm" if is_h else "cont")
        if is_h:
            f0, best = f, score
        elif best != best:
            best = score
    duration = (event[-1][1] - event[0][0]) / FPS
    kind_set = set(kinds)
    if kind_set == {"burst"}:
        return ("SB" if len(kinds) == 1 else "MB"), f0, best
    if kind_set == {"harm"}:
        return "HS", f0, best
    if kind_set == {"cont"}:
        return ("CRS" if duration >= 0.2 else "UNC"), f0, best
    return "CS", f0, best


def detect(body, ambient, args, ref_thr, scores=None):
    """Detect and classify events; returns rows plus intermediate signals
    (nothing is written). Used by analyze() and the annotator. scores: the
    model's frame scores (model_scores.frame_scores) for the model gate."""
    x = bandpass(body)
    level = level_db(x)
    n = len(level)
    thr = np.full(n, ref_thr) if ref_thr is not None else adaptive_threshold(level, args)
    _, p = welch(x, SR, window="hann", nperseg=4096, nfft=NFFT)
    response_db = 10 * np.log10(p + 1e-20)
    amb_rise = click_rise = None
    if ambient is not None:
        a = level_db(bandpass(ambient))[:n]
        amb_rise = np.convolve(a - running_pct(a, 50), np.ones(8) / 8, "same")   # 20 ms smoothing
        # keyboard / tapping clicks: broadband on the ambient mic, no bowel sound there. Smoothed over
        # 10 ms: the raw 5 ms level of this quiet band jumps 6+ dB at random (the old 1-2.5 kHz / 6 dB
        # rule fired at 13-25 % of random moments); now ~1 % on quiet recordings at 9 dB
        hi = level_db(bandpass(ambient, (1000, 6000)))[:n]
        click_rise = np.convolve(hi - running_pct(hi, 50), np.ones(4) / 4, "same")

    # clipping: raw samples (before the band-pass, which hides the flat tops) at or above
    # --clip-level of full scale on either microphone, marked per level frame
    clipped = np.zeros(n, dtype=bool)
    clip_level = getattr(args, "clip_level", None)
    if clip_level is not None and clip_level > 0:
        for raw in (body, ambient):
            if raw is not None:
                idx = np.flatnonzero(np.abs(raw) >= clip_level) // HOP
                clipped[idx[idx < n]] = True

    skip = int(args.skip_start * FPS)
    pulses = [(s, e) for s, e in find_pulses(level, thr) if s >= skip]
    clicks = sum((e - s) / FPS < args.min_pulse for s, e in pulses)
    pulses = [(s, e) for s, e in pulses if (e - s) / FPS >= args.min_pulse]

    rows = []
    for event in group(pulses, int(0.100 * FPS)):
        s, e = event[0][0], event[-1][1]
        duration = (e - s) / FPS
        amb_frac = float((amb_rise[s:e] >= args.ambient_db).mean()) if amb_rise is not None else 0.0
        near = slice(max(0, s - int(0.02 * FPS)), e + int(0.02 * FPS))
        click = (click_rise is not None and args.click_db is not None and duration <= 0.1
                 and click_rise[near].max() >= args.click_db)
        model_peak = ms.event_peak(scores, s / FPS, e / FPS) if scores is not None else float("nan")
        gate = scores is not None and args.model_thr is not None and model_peak < args.model_thr   # NaN: kept
        reason = ("clipped" if clipped[near].any() else "ambient" if amb_frac >= 0.3 else "click" if click else
                  "too long" if duration > args.max_dur else "model" if gate else "")
        kind, f0, score = classify(event, x, response_db, args) if not reason else ("", float("nan"), float("nan"))
        rows.append({"start_s": s / FPS, "end_s": e / FPS, "duration_s": duration, "n_pulses": len(event),
                     "type": kind, "f0_hz": f0, "harmonic_db": score, "peak_db": float(level[s:e].max()),
                     "ambient_frac": amb_frac, "model_peak": model_peak, "rejected": reason})
    return {"rows": rows, "x": x, "n": n, "skip": skip, "clicks": clicks}


def analyze(path, args, ref_thr):
    name = os.path.splitext(os.path.basename(path))[0]
    body, ambient = load(path)
    d = detect(body, ambient, args, ref_thr, ms.frame_scores(path) if args.model_thr is not None else None)
    rows, x, n, skip, clicks = d["rows"], d["x"], d["n"], d["skip"], d["clicks"]
    kept = [r for r in rows if not r["rejected"]]

    with open(os.path.join(args.out, f"{name}_bs_events.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["start_s", "end_s", "duration_s", "n_pulses", "type", "f0_hz",
                                               "harmonic_db", "peak_db", "ambient_frac", "model_peak",
                                               "rejected"])
        writer.writeheader()
        for r in rows:
            writer.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})

    listen = bandpass(body, (80, 2000))
    pad, gap = int(0.15 * SR), np.zeros(int(0.5 * SR))
    for t in TYPES:
        clips = []
        for r in [r for r in kept if r["type"] == t][:args.max_listen]:
            seg = listen[max(0, int(r["start_s"] * SR) - pad):int(r["end_s"] * SR) + pad]
            clips += [seg / max(np.abs(seg).max(), 1e-9) * 0.8, gap]
        if clips:
            sf.write(os.path.join(args.out, f"{name}_{t}.wav"), np.concatenate(clips), SR)

    # timeline: counts per type and sound index (sum |x| inside kept events) per bin
    n_bins = max(1, int(np.ceil(n / FPS / args.bin)))
    counts = {t: np.zeros(n_bins, int) for t in TYPES}
    index = np.zeros(n_bins)
    for r in kept:
        b = min(int(r["start_s"] // args.bin), n_bins - 1)
        counts[r["type"]][b] += 1
        index[b] += np.abs(x[int(r["start_s"] * SR):int(r["end_s"] * SR)]).sum()
    with open(os.path.join(args.out, f"{name}_timeline.csv"), "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["bin_start_min"] + TYPES + ["total", "per_min", "sound_index"])
        for b in range(n_bins):
            total = sum(counts[t][b] for t in TYPES)
            # the last bin can be shorter (and the first loses --skip-start)
            length_min = (min((b + 1) * args.bin * FPS, n) - max(b * args.bin * FPS, skip)) / FPS / 60
            writer.writerow([f"{b * args.bin / 60:.2f}"] + [counts[t][b] for t in TYPES]
                            + [total, f"{total / max(length_min, 1e-9):.1f}", f"{index[b]:.2f}"])
    fig, ax = plt.subplots(figsize=(12, 3.5))
    centers = (np.arange(n_bins) + 0.5) * args.bin / 60
    bottom = np.zeros(n_bins)
    for t in TYPES:
        ax.bar(centers, counts[t], width=0.9 * args.bin / 60, bottom=bottom, color=COLORS[t], label=t)
        bottom += counts[t]
    ax.set_xlabel("time (min)")
    ax.set_ylabel(f"events per {args.bin:g} s")
    ax2 = ax.twinx()
    ax2.plot(centers, index / max(index.max(), 1e-12), "k.-", lw=1, label="sound index (scaled)")
    ax2.set_ylim(0, 1.05)
    ax2.set_ylabel("scaled sound index")
    ax.legend(loc="upper left", fontsize=7, ncol=6)
    ax.set_title(f"{name}: {len(kept)} bowel sounds")
    plt.tight_layout()
    plt.savefig(os.path.join(args.out, f"{name}_timeline.png"), dpi=90)
    plt.close(fig)

    minutes = (n - skip) / FPS / 60
    total = len(kept)
    summary = {"recording": name, "minutes": minutes, "bs": total, "bs_per_min": total / minutes if minutes else 0.0}
    for t in TYPES:
        c = sum(r["type"] == t for r in kept)
        summary[t] = c
        summary[f"{t}_pct"] = 100 * c / total if total else 0.0
    summary.update({"rejected_ambient": sum(r["rejected"] == "ambient" for r in rows),
                    "rejected_click": sum(r["rejected"] == "click" for r in rows),
                    "rejected_too_long": sum(r["rejected"] == "too long" for r in rows),
                    "rejected_model": sum(r["rejected"] == "model" for r in rows),
                    "rejected_clipped": sum(r["rejected"] == "clipped" for r in rows), "clicks": clicks,
                    "threshold": "reference" if ref_thr is not None else "relative"})
    return summary


def reference_threshold(path, args):
    """99th percentile of the reference recording's level + margin, dB."""
    ref_body, _ = load(path)
    ref_level = level_db(bandpass(ref_body))[int(args.skip_start * FPS):]
    return float(np.percentile(ref_level, 99) + args.margin)


def make_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("recordings", nargs="+", help="WAV files (stereo: left ambient, right body)")
    parser.add_argument("--reference", default=None,
                        help="Recording on still skin away from the abdomen (e.g. ../FISC-net-SP-device/data/thigh.wav), same session")
    parser.add_argument("--margin", type=float, default=2.0, help="dB above the reference's 99th percentile")
    parser.add_argument("--bg-window", type=float, default=5.0,
                        help="Adaptive threshold (no --reference): running background window, s")
    parser.add_argument("--bg-pct", type=float, default=20.0,
                        help="Adaptive threshold: percentile of the level taken as the background")
    parser.add_argument("--bg-margin", type=float, default=10.0,
                        help="Adaptive threshold: dB above the running background")
    parser.add_argument("--bg-floor", type=float, default=None,
                        help="Adaptive threshold: never below this level, dB (default none)")
    parser.add_argument("--ambient-db", type=float, default=10.0, help="Ambient rise (dB) marking outside sound")
    parser.add_argument("--click-db", type=float, default=9.0,
                        help="Reject events up to 100 ms that coincide (+-20 ms) with a click this many dB on the "
                             "ambient microphone at 1-6 kHz, 10 ms average (typing, tapping); negative switches it off")
    parser.add_argument("--clip-level", type=float, default=0.99,
                        help="Reject events with a raw sample at this fraction of full scale or more on either "
                             "microphone (clipping); negative switches it off")
    parser.add_argument("--sb-max", type=float, default=0.06, help="Longest pulse counted as a burst, s")
    parser.add_argument("--min-pulse", type=float, default=0.008, help="Shorter pulses are clicks, dropped, s")
    parser.add_argument("--harmonic-db", type=float, default=6.0, help="Harmonic test threshold, dB")
    parser.add_argument("--max-dur", type=float, default=6.0, help="Longest event kept, s")
    parser.add_argument("--model-thr", type=float, default=0.8,
                        help="Model gate: reject events whose FISC-net frame score stays below this; "
                             "negative switches the model off")
    parser.add_argument("--skip-start", type=float, default=1.0, help="Seconds ignored at the start")
    parser.add_argument("--bin", type=float, default=60.0, help="Timeline bin, s (the paper used 180)")
    parser.add_argument("--max-listen", type=int, default=40, help="Events per type in the listening files")
    parser.add_argument("--out", default="data/analysis_bs_types", help="Output folder")
    return parser


if __name__ == "__main__":
    args = make_parser().parse_args()
    if args.click_db is not None and args.click_db < 0:
        args.click_db = None
    if args.model_thr is not None and args.model_thr < 0:
        args.model_thr = None
    os.makedirs(args.out, exist_ok=True)

    ref_thr = None
    if args.reference:
        ref_thr = reference_threshold(args.reference, args)
        print(f"Threshold {ref_thr:.1f} dB = 99th percentile of {os.path.basename(args.reference)} + {args.margin:g} dB")
    else:
        floor = f", at least {args.bg_floor:g} dB" if args.bg_floor is not None else ""
        print(f"No --reference: adaptive threshold {args.bg_margin:g} dB above the running background "
              f"({args.bg_pct:g}th percentile over {args.bg_window:g} s{floor})")

    summaries = []
    print(f"\n{'recording':30s} {'min':>5s} {'BS':>5s} {'/min':>5s}  " + " ".join(f"{t:>10s}" for t in TYPES)
          + f" {'rej amb/click/long/model/clip':>29s}")
    for path in args.recordings:
        s = analyze(path, args, ref_thr)
        summaries.append(s)
        print(f"{s['recording'][:30]:30s} {s['minutes']:5.1f} {s['bs']:5d} {s['bs_per_min']:5.1f}  "
              + " ".join(f"{s[t]:4d} ({s[t + '_pct']:3.0f}%)" for t in TYPES)
              + f" {s['rejected_ambient']:5d}/{s['rejected_click']:d}/{s['rejected_too_long']:d}"
              f"/{s['rejected_model']:d}/{s['rejected_clipped']:d}")
    print(f"{'paper (Du et al. 2018)':30s} {'':5s} {'':5s} {'':5s}  "
          + " ".join(f"{'':4s} ({PAPER[t]:3.0f}%)" if t in PAPER else f"{'-':>10s}" for t in TYPES))
    with open(os.path.join(args.out, "summary.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(summaries[0]))
        writer.writeheader()
        for s in summaries:
            writer.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in s.items()})
    print(f"\nEvents (CSV), listening files per type (WAV), timelines and summary.csv in {args.out}")
