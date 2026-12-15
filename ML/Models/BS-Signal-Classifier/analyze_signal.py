"""
Looks for bowel sounds in device recordings from the signal alone (no
model): short bursts on the body microphone that rise clearly above its
background level in the bowel-sound band and that the ambient microphone
did not hear.

Stereo files from the device: right = body-facing microphone, left =
ambient microphone. Mono files are treated as body only (no ambient check).

Steps, per recording:
  1. band-pass 100-1000 Hz (zero-phase), level in dB every 10 ms (20 ms
     windows), on both microphones
  2. background level = running 20th percentile over 5 s; "rise" = level
     minus background, so slow changes (gain, posture) do not matter
  3. candidate events: runs where the body rise reaches --rise dB, extended
     while it stays above half of that; gaps up to 100 ms are bridged (a
     train of bursts counts as one event)
  4. rejected: shorter than 20 ms, longer than --max-dur s (movement,
     rubbing, breathing), or ambient microphone up by --ambient-db dB or
     more for at least half of the event (outside sound, handling)
  5. rhythm check: autocorrelation of the body rise at lags of 1.5-8 s. A
     strong peak means the activity repeats regularly, which breathing
     (and some movement) does and bowel sounds do not.

Outputs in --out, per recording:
  <name>_events.csv     every candidate with its features and why it was
                        rejected (empty = kept)
  <name>_events.wav     the kept events of the body microphone, one after
                        another with 0.4 s of silence between, to listen to
  <name>_overview.png   one row per minute: body and ambient rise, kept
                        events in green, rejected ones in grey
and summary.csv with one row per recording. Typical bowel-sound rates in
the literature are a few to about 30 per minute (higher after a meal).

Usage (from this folder):
    ../FISC-net/fisc-net/bin/python analyze_signal.py ../FISC-net-SP-device/data/rec00*.wav --out data/analysis_signal
    ../FISC-net/fisc-net/bin/python analyze_signal.py ../FISC-net-SP-device/data/rec0021_*.wav --rise 12 --max-dur 2
"""

import argparse
import csv
import os

import numpy as np
import soundfile as sf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.ndimage import percentile_filter
from scipy.signal import butter, sosfiltfilt, resample_poly

SR = 8000
HOP = 80                     # 10 ms
WIN = 160                    # 20 ms
FPS = SR // HOP              # frames per second
BAND = (100, 1000)


def load(path):
    """Body and ambient (None for mono) at 8 kHz, plus the body at the file's
    own rate for listening, and that rate."""
    y, sr = sf.read(path, always_2d=True)
    body_orig = y[:, 1] if y.shape[1] > 1 else y[:, 0]
    g = np.gcd(sr, SR)
    to8k = (lambda x: x) if sr == SR else (lambda x: resample_poly(x, SR // g, sr // g))
    ambient = to8k(y[:, 0]) if y.shape[1] > 1 else None
    return to8k(body_orig), ambient, body_orig, sr


def rise_db(x):
    """Band level (dB) every 10 ms minus its running background."""
    x = sosfiltfilt(butter(4, BAND, btype="bandpass", fs=SR, output="sos"), x)
    x = np.pad(x, (WIN // 2, WIN))
    n = (len(x) - WIN) // HOP
    frames = np.lib.stride_tricks.sliding_window_view(x, WIN)[::HOP][:n]
    level = 10 * np.log10((frames ** 2).mean(axis=1) + 1e-12)
    background = percentile_filter(level, 20, size=5 * FPS + 1, mode="nearest")
    return level - background


def runs(mask):
    padded = np.concatenate([[0], mask.astype(np.int8), [0]])
    edges = np.flatnonzero(np.diff(padded))
    return list(zip(edges[::2], edges[1::2]))


def find_events(body_rise, high, gap_frames=10):
    """Runs above high/2 that reach high somewhere, with short gaps bridged."""
    above = body_rise >= high / 2
    for start, end in runs(~above):
        if 0 < start and end < len(above) and end - start <= gap_frames:
            above[start:end] = True
    return [(s, e) for s, e in runs(above) if body_rise[s:e].max() >= high]


def peak_freq(segment):
    spectrum = np.abs(np.fft.rfft(segment * np.hanning(len(segment)), n=max(1024, len(segment))))
    freqs = np.fft.rfftfreq(max(1024, len(segment)), 1 / SR)
    band = (freqs >= BAND[0]) & (freqs <= BAND[1])
    p = spectrum[band] ** 2
    return freqs[band][p.argmax()], float((freqs[band] * p).sum() / p.sum())


def rhythm(body_rise):
    """(period s, strength) of the strongest repetition at 1.5-8 s."""
    x = np.clip(body_rise, 0, None)
    x = x - x.mean()
    if len(x) < 10 * FPS or not x.any():
        return None, 0.0
    spec = np.fft.rfft(x, n=2 * len(x))
    ac = np.fft.irfft(spec * np.conj(spec))[:len(x)]
    ac /= ac[0]
    lo, hi = int(1.5 * FPS), min(int(8 * FPS), len(ac) - 1)
    lag = lo + int(np.argmax(ac[lo:hi]))
    return lag / FPS, float(ac[lag])


def analyze(path, args):
    name = os.path.splitext(os.path.basename(path))[0]
    body, ambient, body_orig, sr = load(path)
    b_rise = rise_db(body)
    a_rise = rise_db(ambient)[:len(b_rise)] if ambient is not None else None
    n = len(b_rise)
    skip = int(args.skip_start * FPS)
    clipped = int((np.abs(body_orig) >= 0.999).sum())

    rows = []
    for s, e in find_events(b_rise, args.rise):
        if s < skip:
            continue
        dur = (e - s) / FPS
        amb_frac = float((a_rise[s:e] >= args.ambient_db).mean()) if a_rise is not None else 0.0
        reason = ("too short" if dur < 0.02 else
                  "too long" if dur > args.max_dur else
                  "ambient" if amb_frac >= 0.5 else "")
        pf, centroid = peak_freq(body[s * HOP:e * HOP])
        rows.append({"start_s": s / FPS, "end_s": e / FPS, "duration_s": dur,
                     "peak_rise_db": float(b_rise[s:e].max()),
                     "ambient_max_rise_db": float(a_rise[s:e].max()) if a_rise is not None else float("nan"),
                     "peak_freq_hz": pf, "centroid_hz": centroid, "rejected": reason})
    kept = [r for r in rows if not r["rejected"]]

    with open(os.path.join(args.out, f"{name}_events.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["start_s"])
        writer.writeheader()
        for r in rows:
            writer.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})

    pad, silence = int(0.1 * sr), np.zeros(int(0.4 * sr))
    clips = []
    for r in kept:
        a, b = max(0, int(r["start_s"] * sr) - pad), min(len(body_orig), int(r["end_s"] * sr) + pad)
        clip = body_orig[a:b]
        clips += [clip / max(np.abs(clip).max(), 1e-6) * 0.8, silence]
    if clips:
        sf.write(os.path.join(args.out, f"{name}_events.wav"), np.concatenate(clips), sr)

    minutes = (n - skip) / FPS / 60
    period, strength = rhythm(b_rise[skip:])
    in_events = sum(r["end_s"] - r["start_s"] for r in kept) / max((n - skip) / FPS, 1e-9)
    counts = {k: sum(r["rejected"] == k for r in rows) for k in ("too short", "too long", "ambient")}
    durs = [r["duration_s"] for r in kept]
    summary = {"recording": name, "minutes": minutes, "kept_events": len(kept),
               "events_per_min": len(kept) / minutes if minutes else 0.0,
               "pct_time_in_events": 100 * in_events,
               "median_duration_s": float(np.median(durs)) if durs else float("nan"),
               "median_peak_freq_hz": float(np.median([r["peak_freq_hz"] for r in kept])) if kept else float("nan"),
               "rejected_ambient": counts["ambient"], "rejected_too_long": counts["too long"],
               "rejected_too_short": counts["too short"],
               "rhythm_period_s": period if period else float("nan"), "rhythm_strength": strength,
               "clipped_samples": clipped}

    rows_per_fig = int(np.ceil(n / FPS / 60))
    fig, axes = plt.subplots(rows_per_fig, 1, figsize=(16, 1.9 * rows_per_fig + 0.6), squeeze=False)
    t = np.arange(n) / FPS
    for i, ax in enumerate(axes[:, 0]):
        lo, hi = i * 60, (i + 1) * 60
        m = (t >= lo) & (t < hi)
        ax.plot(t[m], b_rise[m], lw=0.5, color="tab:red", label="body rise (dB)")
        if a_rise is not None:
            ax.plot(t[m], a_rise[m], lw=0.5, color="tab:blue", alpha=0.7, label="ambient rise (dB)")
        ax.axhline(args.rise, color="k", ls="--", lw=0.6)
        for r in rows:
            if r["end_s"] >= lo and r["start_s"] < hi:
                ax.axvspan(r["start_s"], r["end_s"], color="grey" if r["rejected"] else "tab:green",
                           alpha=0.25 if r["rejected"] else 0.45)
        ax.set_xlim(lo, hi)
        ax.set_ylim(-5, max(30, args.rise + 15))
        ax.set_ylabel(f"{lo // 60}-{lo // 60 + 1} min", fontsize=8)
    axes[0, 0].legend(loc="upper right", fontsize=7)
    axes[0, 0].set_title(f"{name}: {len(kept)} events kept (green), {len(rows) - len(kept)} rejected (grey); "
                         f"threshold +{args.rise:g} dB")
    axes[-1, 0].set_xlabel("time (s)")
    plt.tight_layout()
    plt.savefig(os.path.join(args.out, f"{name}_overview.png"), dpi=80)
    plt.close(fig)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("recordings", nargs="+", help="WAV files (stereo: left ambient, right body)")
    parser.add_argument("--rise", type=float, default=10.0,
                        help="dB above the background a body burst must reach (default 10)")
    parser.add_argument("--max-dur", type=float, default=3.0, help="Longest event kept, s (default 3)")
    parser.add_argument("--ambient-db", type=float, default=4.0,
                        help="Ambient rise (dB) that marks an outside sound (default 4)")
    parser.add_argument("--skip-start", type=float, default=1.0, help="Seconds ignored at the start (default 1)")
    parser.add_argument("--out", default="data/analysis_signal", help="Output folder")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    summaries = []
    print(f"{'recording':30s} {'min':>5s} {'events':>6s} {'/min':>5s} {'%time':>5s} {'med dur':>7s} "
          f"{'peak Hz':>7s} {'rej amb/long':>12s} {'rhythm':>14s} {'clip':>5s}")
    for path in args.recordings:
        s = analyze(path, args)
        summaries.append(s)
        rhythm_txt = (f"{s['rhythm_period_s']:.1f}s r={s['rhythm_strength']:.2f}"
                      if s["rhythm_period_s"] == s["rhythm_period_s"] else "-")
        print(f"{s['recording'][:30]:30s} {s['minutes']:5.1f} {s['kept_events']:6d} {s['events_per_min']:5.1f} "
              f"{s['pct_time_in_events']:5.1f} {s['median_duration_s']:7.2f} {s['median_peak_freq_hz']:7.0f} "
              f"{s['rejected_ambient']:5d}/{s['rejected_too_long']:<6d} {rhythm_txt:>14s} {s['clipped_samples']:5d}")
    with open(os.path.join(args.out, "summary.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(summaries[0]))
        writer.writeheader()
        for s in summaries:
            writer.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in s.items()})
    print(f"\nPer-recording events (CSV), listening files (WAV), plots (PNG) and summary.csv in {args.out}")
