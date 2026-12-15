"""
Demo / validation for bowel_sound_model_3.py

1. One example clip per class: waveform + spectrogram (all the same length)
2. Statistics over many clips per class, next to the paper's Table 1
3. Fig. 3-style sweep: spectral flatness vs CIT ratio (continuous ratios)
4. WAV export of the examples
"""

import os
import numpy as np
import matplotlib.pyplot as plt
import soundfile as sf
from scipy.signal import welch, spectrogram
from bowel_sound_model_3 import (CLASSES, TABLE1, SynthConfig, generate_clip)

cfg = SynthConfig()
FS = cfg.fs
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output_v3")
os.makedirs(OUT, exist_ok=True)


def event_segment(x, m):
    i0, i1 = int(m["event_onset"] * FS), int(m["event_offset"] * FS)
    return x[i0:i1]


def flatness(seg, band=(100, 3000)):
    f, P = welch(seg, FS, nperseg=min(1024, len(seg)))
    P = P[(f >= band[0]) & (f <= band[1])] + 1e-20
    return np.exp(np.mean(np.log(P))) / np.mean(P)


def centroid(seg):
    f, P = welch(seg, FS, nperseg=min(1024, len(seg)))
    return np.sum(f * P) / np.sum(P)


# ---------------------------------------------------------------------
# 1. Example clips
# ---------------------------------------------------------------------
fig, axes = plt.subplots(4, 2, figsize=(12, 10))
for row, cls in enumerate(CLASSES):
    x, m = generate_clip(cls, cfg=cfg, seed=row + 1)
    t = np.arange(len(x)) / FS
    ax = axes[row, 0]
    ax.plot(t, x, lw=0.5)
    ax.axvspan(m["event_onset"], m["event_offset"], color="orange", alpha=0.15)
    extra = f", pulse rate={m['pulse_rate']:.0f} Hz" if cls == "HS" else ""
    ax.set_title(f"{cls}: {m['n_iwc']} IWCs, CIT ratio={m['cit_ratio_actual']:.2f}, "
                 f"f0={m['f0']:.0f} Hz{extra}", fontsize=9)
    ax.set_xlim(0, cfg.clip_len)
    # spectrogram zoomed on the event
    pad = 0.05
    i0 = max(0, int((m["event_onset"] - pad) * FS))
    i1 = min(len(x), int((m["event_offset"] + pad) * FS))
    # linear magnitude, normalised, 0-2000 Hz: same display as paper Fig. 2
    # (a dB scale makes low-level energy look spread over all frequencies)
    f, tt, S = spectrogram(x[i0:i1], FS, nperseg=2048, noverlap=1984)
    keep = f <= 2000
    Z = np.sqrt(S[keep])
    axes[row, 1].pcolormesh(tt + i0 / FS, f[keep], Z / Z.max(),
                            cmap="magma_r", shading="auto")
    axes[row, 1].set_title(f"{cls} spectrogram (event zoom)", fontsize=9)
    axes[row, 1].set_ylabel("Hz")
    sf.write(f"{OUT}/example_{cls}.wav", x, FS)
axes[-1, 0].set_xlabel("Time (s)")
axes[-1, 1].set_xlabel("Time (s)")
plt.tight_layout()
plt.savefig(f"{OUT}/1_examples.png", dpi=130)
plt.close()

# ---------------------------------------------------------------------
# 2. Statistics vs Table 1
# ---------------------------------------------------------------------
N_PER = 100
print(f"\nAll clips: {cfg.clip_len} s = {int(cfg.clip_len * FS)} samples\n")
hdr = f"{'type':4} {'duration ms (Table 1)':>26} {'CIT ratio (Table 1)':>26} " \
      f"{'n_iwc':>9} {'centroid Hz':>12} {'flatness':>12}"
print(hdr)
print("-" * len(hdr))
for cls in CLASSES:
    d, r, n, c, fl, lens = [], [], [], [], [], set()
    for s in range(N_PER):
        x, m = generate_clip(cls, cfg=cfg, seed=1000 + s)
        seg = event_segment(x, m)
        lens.add(len(x))
        d.append(m["event_duration"] * 1e3)
        r.append(m["cit_ratio_actual"])
        n.append(m["n_iwc"])
        c.append(centroid(seg))
        fl.append(flatness(seg))
    assert lens == {int(round(cfg.clip_len * FS))}
    t1d = TABLE1[cls]["duration"]
    t1r = TABLE1[cls]["cit_ratio"]
    rr = "single IWC" if cls == "SB" else f"{np.nanmin(r):.2f}-{np.nanmax(r):.2f}"
    t1rs = ">1.7-5" if t1r is None else f"{t1r[0]}-{t1r[1]}"
    print(f"{cls:4} {min(d):5.0f}-{max(d):5.0f} ({t1d[0]*1e3:.0f}-{t1d[1]*1e3:.0f})"
          f"{'':>5} {rr:>12} ({t1rs:>8}) {min(n):4d}-{max(n):<4d} "
          f"{np.percentile(c, 5):5.0f}-{np.percentile(c, 95):<5.0f}"
          f"{np.percentile(fl, 5):6.3f}-{np.percentile(fl, 95):.3f}")
print("(centroid & flatness: 5th-95th percentile over the event segment; "
      "flatness band 100-3000 Hz, not necessarily the paper's method)\n")

# ---------------------------------------------------------------------
# 3. Flatness vs CIT ratio (Fig. 3 style), continuous ratios.
#    Like the paper's Sec. 3.2 experiment, the IWC is held FIXED and only
#    the CIT ratio varies, with Gaussian n(t) added. Two curves:
#      - with n(t): flatness rises with CIT ratio (reproduces Fig. 3)
#      - clean    : flat. The rise comes from sparser sounds exposing more
#                   of the noise floor between bursts, not from the IWCs.
# ---------------------------------------------------------------------
fixed = SynthConfig(td_range=(0.02, 0.02), peak_frac_range=(0.146, 0.146),
                    f0_range=(400, 400), broadband_range=(0, 0),
                    chirp_range=(0, 0), drift_range=(0, 0), f_jitter=0.0)
ratios = np.exp(np.random.default_rng(0).uniform(np.log(0.03), np.log(4.0), 300))
colors = {"HS": "tab:purple", "CRS": "tab:red", "MB": "tab:blue", "SB": "tab:green"}
fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharex=True)
for ax, noise in zip(axes, (0.02, 0.0)):
    for i, rv in enumerate(ratios):
        x, m = generate_clip(cit_ratio=rv, cfg=fixed, seed=5000 + i)
        x = x + np.random.default_rng(i).normal(0, noise, len(x))
        ax.scatter(m["cit_ratio_actual"], flatness(event_segment(x, m)),
                   s=8, c=colors[m["label"]])
    for b in (0.2, 0.8):
        ax.axvline(b, ls="--", c="gray")
    ax.set_xscale("log")
    ax.set_xlabel("CIT ratio")
    ax.set_title("fixed IWC + n(t) (cf. Fig. 3)" if noise else "fixed IWC, clean")
axes[0].set_ylabel("Spectral flatness (100-3000 Hz)")
for k, c in colors.items():
    if k != "SB":
        axes[0].scatter([], [], c=c, s=8, label=k)
axes[0].legend()
plt.tight_layout()
plt.savefig(f"{OUT}/2_flatness_vs_cit_ratio.png", dpi=130)
plt.close()

print("Done. Files written to", OUT)
