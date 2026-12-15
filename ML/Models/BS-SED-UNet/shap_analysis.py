"""
SHAP analysis of the trained BS-SED-UNet, the counterpart of the paper's
Figs. 5 and 6, computed with GradientSHAP (expected gradients) in plain
PyTorch -- no shap/captum dependency.

For an input clip x, baselines b drawn from training clips and a scalar
model output f, GradientSHAP averages (x - b) * grad f(b + a(x - b)) over
random b and a ~ U(0, 1). Each (frame, MFCC) cell gets a signed value:
positive pushes f up (towards "bowel sound"), negative pushes it down,
and all values sum approximately to f(x) - E[f(b)].

f is the model's summed frame probability over the clip (its expected
number of bowel-sound frames), or with --target labeled only over the
annotated bowel-sound frames.

Outputs (default results/shap/):
    shap_global.png / .csv   mean |SHAP| share per MFCC coefficient (cf. paper Fig. 6)
    shap_<recording>.png     MFCC input, SHAP map, probabilities vs labels (cf. Fig. 5)

Usage:
    python shap_analysis.py                          # test split, 3 example recordings
    python shap_analysis.py --recordings 129_c.wav 82_q.wav --target labeled
"""

import argparse
import logging
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
import pandas as pd
import torch

import config
import features
import inference
from evaluate import load_split_recordings
from model import load_deploy_model

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# Chart tokens (reference palette, light surface).
SURFACE, INK, INK_2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
BLUE, RED = "#2a78d6", "#e34948"
SEQUENTIAL = LinearSegmentedColormap.from_list("seq_blue", ["#cde2fb", "#86b6ef", "#2a78d6", "#184f95", "#0d366b"])
DIVERGING = LinearSegmentedColormap.from_list("div_blue_red", ["#184f95", "#2a78d6", "#f0efec", "#e34948", "#9e2a2a"])


def standardized_clips(logmel_clips, stats):
    return features.standardize(features.logmel_to_mfcc(logmel_clips), stats)


def background_clips(stats, count, rng):
    """Standardized MFCC clips from the training split, used as SHAP baselines."""
    split = pd.read_csv(config.RECORDINGS_FILE)["split"].to_numpy()
    with np.load(config.FEATURES_FILE) as data:
        train = np.flatnonzero(split[data["recording"]] == "train")
        chosen = np.sort(rng.choice(train, size=min(count, len(train)), replace=False))
        logmel = data["logmel"][chosen].astype(np.float32)
    return torch.from_numpy(standardized_clips(logmel, stats))


def gradient_shap(model, x, baselines, n_samples, frame_mask, generator):
    """Attributions (T, N_MFCC) for f = sum over masked frames of the frame probability."""
    pick = torch.randint(len(baselines), (n_samples,), generator=generator)
    b = baselines[pick]
    alpha = torch.rand(n_samples, 1, 1, generator=generator)
    path = (b + alpha * (x - b)).requires_grad_(True)
    model(path).mul(frame_mask).sum().backward()
    attr = ((x - b) * path.grad).mean(0)
    with torch.no_grad():
        target = float(model(x[None]).mul(frame_mask).sum() - model(b).mul(frame_mask).sum(-1).mean())
    # Completeness: SHAP values should sum to f(x) - E[f(b)]; report the relative gap.
    gap = abs(float(attr.sum()) - target) / max(abs(target), 1e-6)
    return attr.numpy(), gap


def style_axis(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.xaxis.label.set_color(INK_2)
    ax.yaxis.label.set_color(INK_2)


def plot_global(share, path, n_recordings):
    fig, ax = plt.subplots(figsize=(8, 3.6), facecolor=SURFACE)
    style_axis(ax)
    coeffs = np.arange(len(share))
    ax.bar(coeffs, 100 * share, width=0.7, color=BLUE, zorder=2)
    ax.grid(axis="y", color=GRID, linewidth=0.6, zorder=0)
    for c in np.argsort(share)[-3:]:                     # label only the top 3
        ax.annotate(f"{100 * share[c]:.1f}%", (c, 100 * share[c]), textcoords="offset points",
                    xytext=(0, 3), ha="center", fontsize=8, color=INK_2)
    ax.set_xticks(coeffs[::2] if len(share) > 24 else coeffs)
    ax.set_xlabel("MFCC coefficient")
    ax.set_ylabel("Share of total |SHAP| (%)")
    ax.set_title(f"Global MFCC importance for bowel-sound detection ({n_recordings} recordings)",
                 color=INK, fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_example(name, mfcc, attr, raw, labels, post, threshold, path):
    t_max = len(raw) * config.FRAME_DURATION
    extent = [0, t_max, -0.5, mfcc.shape[1] - 0.5]
    fig, axes = plt.subplots(3, 1, figsize=(9, 6.4), sharex=True, facecolor=SURFACE,
                             gridspec_kw={"height_ratios": [1, 1, 0.8]})

    ax = axes[0]
    style_axis(ax)
    im = ax.imshow(mfcc.T, origin="lower", aspect="auto", cmap=SEQUENTIAL, extent=extent,
                   interpolation="nearest")
    ax.set_ylabel("MFCC coeff.")
    ax.set_title(f"(a) Input MFCCs (z-scored), {name}", color=INK, fontsize=9, loc="left")
    fig.colorbar(im, ax=ax, pad=0.01).ax.tick_params(colors=MUTED, labelsize=7)

    ax = axes[1]
    style_axis(ax)
    vmax = np.percentile(np.abs(attr), 99) or 1e-9
    im = ax.imshow(attr.T, origin="lower", aspect="auto", cmap=DIVERGING, vmin=-vmax, vmax=vmax,
                   extent=extent, interpolation="nearest")
    ax.set_ylabel("MFCC coeff.")
    ax.set_title("(b) SHAP map: red pushes towards bowel sound, blue away", color=INK, fontsize=9, loc="left")
    cbar = fig.colorbar(im, ax=ax, pad=0.01)
    cbar.ax.tick_params(colors=MUTED, labelsize=7)

    ax = axes[2]
    style_axis(ax)
    times = (np.arange(len(raw)) + 0.5) * config.FRAME_DURATION
    for start, end in inference.events_from_labels(labels):
        ax.axvspan(start * config.FRAME_DURATION, end * config.FRAME_DURATION, color=GRID, zorder=0)
    for start, end in inference.events_from_labels(post):
        ax.plot([start * config.FRAME_DURATION, end * config.FRAME_DURATION], [1.06, 1.06],
                color=RED, linewidth=4, solid_capstyle="butt", zorder=3)
    ax.plot(times, raw, color=BLUE, linewidth=2, zorder=2)
    ax.axhline(threshold, color=MUTED, linewidth=1, linestyle="--", zorder=1)
    ax.set_ylim(0, 1.12)
    ax.set_xlim(0, t_max)
    ax.set_ylabel("P(bowel sound)")
    ax.set_xlabel("Time (s)")
    ax.set_title("(c) Frame probability, annotated events (gray) and detected events (red)",
                 color=INK, fontsize=9, loc="left")
    handles = [plt.Line2D([], [], color=BLUE, linewidth=2, label="frame probability"),
               plt.Rectangle((0, 0), 1, 1, color=GRID, label="annotated event"),
               plt.Line2D([], [], color=RED, linewidth=4, label="detected event"),
               plt.Line2D([], [], color=MUTED, linestyle="--", linewidth=1, label=f"threshold {threshold:g}")]
    legend = ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=7, frameon=False)
    for text in legend.get_texts():
        text.set_color(INK_2)

    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test", choices=["train", "val", "test"])
    parser.add_argument("--weights", default=os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt"))
    parser.add_argument("--recordings", nargs="*", default=None,
                        help="Recordings to plot (default: the 3 in the split with the most annotated events)")
    parser.add_argument("--target", default="all", choices=["all", "labeled"],
                        help="Explain summed probability over all frames, or only annotated BS frames")
    parser.add_argument("--background", type=int, default=64, help="Training clips used as baselines")
    parser.add_argument("--samples", type=int, default=16, help="GradientSHAP samples per clip")
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "shap"))
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    torch.manual_seed(config.RANDOM_SEED)
    generator = torch.Generator().manual_seed(config.RANDOM_SEED)
    rng = np.random.default_rng(config.RANDOM_SEED)
    stats = features.load_norm_stats()
    thresholds = inference.load_thresholds()
    model = load_deploy_model(args.weights).requires_grad_(False)   # gradients w.r.t. inputs only
    baselines = background_clips(stats, args.background, rng)

    recordings = list(load_split_recordings(args.split))
    if args.recordings:
        wanted = set(args.recordings)
        examples = [r for r in recordings if r[0] in wanted]
        missing = wanted - {r[0] for r in examples}
        if missing:
            log.warning("Not in the %s split: %s", args.split, sorted(missing))
    else:
        examples = sorted(recordings, key=lambda r: -len(inference.events_from_labels(r[2])))[:3]
    example_names = {r[0] for r in examples}

    total_abs = np.zeros(config.N_MFCC)
    gaps = []
    for index, (name, logmel, labels, _) in enumerate(recordings):
        clips, starts = inference.clip_inputs(logmel, stats)
        attr_full = np.zeros((len(logmel), config.N_MFCC))
        count = np.zeros(len(logmel))
        for clip, start in zip(clips, starts):
            clip_labels = features.periodic_extend(labels[start:start + config.N_FRAMES])
            mask = torch.ones(config.N_FRAMES) if args.target == "all" else torch.from_numpy(clip_labels).float()
            if args.target == "labeled" and not clip_labels.any():
                continue
            attr, gap = gradient_shap(model, torch.from_numpy(clip), baselines, args.samples, mask, generator)
            gaps.append(gap)
            frames = min(config.N_FRAMES, len(logmel) - start)   # real frames, not periodic copies
            total_abs += np.abs(attr[:frames]).sum(0)
            if name in example_names:
                idx = (start + np.arange(config.N_FRAMES)) % len(logmel)
                np.add.at(attr_full, idx, attr)
                np.add.at(count, idx, 1)
        if name in example_names:
            predict = lambda batch: model(torch.from_numpy(batch)).detach().numpy()
            raw = inference.predict_frames(predict, logmel, stats)
            _, post = inference.postprocess(raw, thresholds)
            mfcc = features.standardize(features.logmel_to_mfcc(logmel), stats)
            plot_example(name, mfcc, attr_full / np.maximum(count, 1)[:, None], raw, labels, post,
                         thresholds["frame"], os.path.join(args.out, f"shap_{os.path.splitext(name)[0]}.png"))
            log.info("Wrote example plot for %s", name)
        if (index + 1) % 50 == 0:
            log.info("Processed %d/%d recordings", index + 1, len(recordings))

    share = total_abs / total_abs.sum()
    order = np.argsort(share)[::-1]
    cumulative = np.cumsum(share)
    pd.DataFrame({"coefficient": np.arange(config.N_MFCC), "share": share, "cumulative_share": cumulative}).to_csv(
        os.path.join(args.out, "shap_global.csv"), index=False)
    plot_global(share, os.path.join(args.out, "shap_global.png"), len(recordings))

    print(f"\nGlobal MFCC importance ({args.split} split, {len(recordings)} recordings, target={args.target})")
    print("  top coefficients: " + ", ".join(f"{c} ({100 * share[c]:.1f}%)" for c in order[:8]))
    for k in (8, 12, 16, 20, 24, 32):
        if k <= config.N_MFCC:
            print(f"  coefficients 0-{k - 1:<2d} hold {100 * cumulative[k - 1]:5.1f}% of total |SHAP|")
    print(f"  GradientSHAP completeness gap |sum SHAP - (f(x) - E[f(b)])| / |f(x) - E[f(b)]|: "
          f"median {100 * np.median(gaps):.0f}% (under ~20% is fine; raise --samples to reduce)")
    print(f"  plots and CSV in {args.out}")


if __name__ == "__main__":
    main()
