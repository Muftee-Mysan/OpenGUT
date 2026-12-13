"""
Plots examples of the bowel-sound types found by classify_bs.py, in the
style of Figure 2 of Du et al. (Sensors 2018): for each example the
waveform (top) and spectrogram (bottom, 0-1500 Hz), with the event marked.

The body microphone (right channel) is drawn in red, the ambient microphone
(left) in light blue on the same scale, so you can see that the outside was
quiet during the event. Both are band-passed 80-2000 Hz (removes breathing
drift). Each example shows --pad s of context on either side.

For each recording it writes into the same folder as the events:
  <name>_types_gallery.png    one example of each type, side by side
  <name>_<TYPE>_examples.png  up to --n examples of each type

Usage (from this folder, after classify_bs.py):
    ../FISC-net/fisc-net/bin/python plot_bs_types.py ../FISC-net-SP-device/data/rec0048_2026-12-02_22-24-58.wav
    ../FISC-net/fisc-net/bin/python plot_bs_types.py ../FISC-net-SP-device/data/gut.wav "../FISC-net-SP-device/data/no enclosure.wav" --n 12 --select random
"""

import argparse
import csv
import os

import numpy as np
import soundfile as sf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import butter, resample_poly, sosfiltfilt, spectrogram

SR = 16000
TYPES = ["SB", "MB", "CRS", "HS", "CS", "UNC"]
NAMES = {"SB": "single burst", "MB": "multiple bursts", "CRS": "continuous random sound",
         "HS": "harmonic sound", "CS": "combination sound", "UNC": "unclassified"}


def load(path):
    y, sr = sf.read(path, always_2d=True)
    if sr != SR:
        g = np.gcd(sr, SR)
        y = resample_poly(y, SR // g, sr // g, axis=0)
    sos = butter(4, [80, 2000], btype="bandpass", fs=SR, output="sos")
    body = sosfiltfilt(sos, y[:, 1] if y.shape[1] > 1 else y[:, 0])
    ambient = sosfiltfilt(sos, y[:, 0]) if y.shape[1] > 1 else None
    return body, ambient


def pick(events, n, how, seed=0):
    if how == "loudest":
        return sorted(events, key=lambda r: -float(r["peak_db"]))[:n]
    if how == "random":
        rng = np.random.default_rng(seed)
        return [events[i] for i in sorted(rng.choice(len(events), min(n, len(events)), replace=False))]
    return events[:n]


def draw(fig, spec, body, ambient, r, pad, title_prefix=""):
    """Waveform over spectrogram for one event, in the given gridspec cell."""
    start, end = float(r["start_s"]), float(r["end_s"])
    a, b = max(0, int((start - pad) * SR)), min(len(body), int((end + pad) * SR))
    t = np.arange(a, b) / SR
    inner = spec.subgridspec(2, 1, height_ratios=[1, 1], hspace=0.05)
    wave = fig.add_subplot(inner[0])
    peak = max(np.abs(body[a:b]).max(), 1e-9)
    if ambient is not None:
        wave.plot(t, ambient[a:b] / peak, color="tab:blue", alpha=0.5, lw=0.5, label="ambient")
    wave.plot(t, body[a:b] / peak, color="tab:red", lw=0.5, label="body")
    wave.axvspan(start, end, color="gold", alpha=0.25)
    wave.set_xlim(t[0], t[-1])
    wave.set_ylim(-1.05, 1.05)
    wave.set_xticks([])
    wave.set_yticks([])
    extra = f", f0 {float(r['f0_hz']):.0f} Hz" if r["type"] == "HS" and r["f0_hz"] not in ("", "nan") else ""
    wave.set_title(f"{title_prefix}{start:.2f} s, {1000 * (end - start):.0f} ms, {r['n_pulses']} pulse(s){extra}",
                   fontsize=7)
    sp = fig.add_subplot(inner[1], sharex=wave)
    nper = 256 if (b - a) > 2048 else 128
    f, ts, s = spectrogram(body[a:b], SR, window="hann", nperseg=nper, noverlap=nper - 16)
    keep = f <= 1500
    sp.pcolormesh(t[0] + ts, f[keep], 10 * np.log10(s[keep] + 1e-16), shading="auto", cmap="magma")
    sp.axvline(start, color="w", lw=0.6, ls="--")
    sp.axvline(end, color="w", lw=0.6, ls="--")
    sp.set_ylim(0, 1500)
    sp.tick_params(labelsize=6)
    sp.set_xlabel("time (s)", fontsize=6)
    sp.set_ylabel("Hz", fontsize=6)
    return wave


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("recordings", nargs="+", help="The same WAV files given to classify_bs.py")
    parser.add_argument("--events-dir", default="data/analysis_bs_types", help="classify_bs.py output folder")
    parser.add_argument("--n", type=int, default=8, help="Examples per type")
    parser.add_argument("--select", default="loudest", choices=["loudest", "random", "first"],
                        help="Which events to show (default the loudest, i.e. the clearest)")
    parser.add_argument("--pad", type=float, default=0.15, help="Context on either side, s")
    args = parser.parse_args()

    for path in args.recordings:
        name = os.path.splitext(os.path.basename(path))[0]
        events_csv = os.path.join(args.events_dir, f"{name}_bs_events.csv")
        if not os.path.exists(events_csv):
            print(f"{name}: no {events_csv}, run classify_bs.py first")
            continue
        with open(events_csv) as f:
            kept = [r for r in csv.DictReader(f) if not r["rejected"]]
        body, ambient = load(path)
        by_type = {t: [r for r in kept if r["type"] == t] for t in TYPES}
        present = [t for t in TYPES if by_type[t]]
        if not present:
            print(f"{name}: no kept events")
            continue

        fig = plt.figure(figsize=(3.2 * len(present), 4.2))
        grid = fig.add_gridspec(1, len(present), wspace=0.35)
        for i, t in enumerate(present):
            best = pick(by_type[t], 1, args.select)[0]
            wave = draw(fig, grid[i], body, ambient, best, args.pad, f"{t} ({NAMES[t]})\n")
            if i == 0:
                wave.legend(loc="upper left", fontsize=6)
        fig.suptitle(f"{name}: one example per type (yellow = event; body red, ambient blue, same scale)",
                     fontsize=9)
        out = os.path.join(args.events_dir, f"{name}_types_gallery.png")
        fig.savefig(out, dpi=110, bbox_inches="tight")
        plt.close(fig)
        print(out)

        for t in present:
            chosen = pick(by_type[t], args.n, args.select)
            cols = min(4, len(chosen))
            rows = int(np.ceil(len(chosen) / cols))
            fig = plt.figure(figsize=(3.4 * cols, 3.6 * rows))
            grid = fig.add_gridspec(rows, cols, wspace=0.3, hspace=0.45)
            for k, r in enumerate(chosen):
                wave = draw(fig, grid[k // cols, k % cols], body, ambient, r, args.pad)
                if k == 0:
                    wave.legend(loc="upper left", fontsize=6)
            fig.suptitle(f"{name}: {t} ({NAMES[t]}), {len(chosen)} of {len(by_type[t])} ({args.select})", fontsize=10)
            out = os.path.join(args.events_dir, f"{name}_{t}_examples.png")
            fig.savefig(out, dpi=100, bbox_inches="tight")
            plt.close(fig)
            print(out)


if __name__ == "__main__":
    main()
