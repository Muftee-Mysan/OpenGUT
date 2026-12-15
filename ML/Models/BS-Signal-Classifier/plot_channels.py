"""
Plots both microphones of a device recording, one above the other with the
same time axis: waveform and spectrogram (0-1500 Hz) of the ambient (left)
and the body-facing (right) microphone.

Usage (from this folder):
    ../FISC-net/fisc-net/bin/python plot_channels.py ../FISC-net-SP-device/data/rec0021_2026-12-01_15-26-16.wav
    ../FISC-net/fisc-net/bin/python plot_channels.py ../FISC-net-SP-device/data/rec0036_*.wav --start 120 --length 30
Writes <name>_<start>s_channels.png into --out (default data/plots).
"""

import argparse
import os

import numpy as np
import soundfile as sf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import butter, sosfiltfilt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("recordings", nargs="+")
    parser.add_argument("--start", type=float, default=0.0, help="Start time, s")
    parser.add_argument("--length", type=float, default=60.0, help="Length shown, s (default 60)")
    parser.add_argument("--fmax", type=float, default=1500.0, help="Top of the spectrogram, Hz")
    parser.add_argument("--out", default="data/plots")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    for path in args.recordings:
        y, sr = sf.read(path, always_2d=True)
        a, b = int(args.start * sr), int((args.start + args.length) * sr)
        y = y[a:b]
        channels = [("ambient (left)", y[:, 0]), ("body (right)", y[:, 1])] if y.shape[1] > 1 else [("mono", y[:, 0])]
        sos = butter(4, [80, min(2000, sr / 2 - 1)], btype="bandpass", fs=sr, output="sos")
        t = args.start + np.arange(len(y)) / sr
        peak = max(np.abs(sosfiltfilt(sos, x)).max() for _, x in channels) or 1.0

        fig, axes = plt.subplots(2 * len(channels), 1, figsize=(16, 3 * len(channels) + 1.5), sharex=True,
                                 gridspec_kw={"height_ratios": [1, 1.6] * len(channels)})
        for i, (label, x) in enumerate(channels):
            wave, spec = axes[2 * i], axes[2 * i + 1]
            wave.plot(t, sosfiltfilt(sos, x), lw=0.4, color="tab:blue" if "ambient" in label else "tab:red")
            wave.set_ylim(-peak * 1.05, peak * 1.05)        # same scale for both mics
            wave.set_ylabel(f"{label}\n80-2000 Hz", fontsize=8)
            spec.specgram(x, NFFT=512, Fs=sr, noverlap=384, xextent=(t[0], t[-1]), cmap="magma")
            spec.set_ylim(0, args.fmax)
            spec.set_ylabel(f"{label}\nHz", fontsize=8)
        axes[0].set_title(f"{os.path.basename(path)}: {args.start:g}-{args.start + len(y) / sr:g} s "
                          "(waveforms on the same scale)")
        axes[-1].set_xlabel("time (s)")
        plt.tight_layout()
        name = os.path.splitext(os.path.basename(path))[0]
        out = os.path.join(args.out, f"{name}_{args.start:g}s_channels.png")
        plt.savefig(out, dpi=90)
        plt.close(fig)
        print(out)


if __name__ == "__main__":
    main()
