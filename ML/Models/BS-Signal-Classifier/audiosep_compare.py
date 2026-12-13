"""Does AudioSep (text-queried sound separation) help find bowel sounds?

For each recording the body microphone is passed through AudioSep with one or
more text queries (default "stomach rumble" and "gurgling", both AudioSet
classes), and classify_bs.py is run on the original and on every separated
signal. The comparison reports:

  - BS counts and types before / after separation
  - agreement: share of original events still found after separation, and
    share of new events that were not found before
  - level change (dB) inside the original BS events, in the background between
    events, and inside events rejected as outside noise. A useful separation
    keeps the events (about 0 dB) and lowers the background and the noise
    (negative dB); "contrast gain" = events change - background change.

Each separated signal is thresholded against the reference (still thigh)
recording separated with the same query, so the absolute threshold stays
comparable.

Outputs in --out:
  <name>__<query>.wav         stereo like the device (left = original ambient,
                              right = separated body), float. Open it in
                              Audacity or in the annotator (see below).
  <name>__<query>_listen.wav  left = original body, right = separated body,
                              band-passed 80-2000 Hz, same gain on both
  <name>__<query>_bs_events.csv, <name>_compare.png, comparison.csv

Needs a Python environment with AudioSep's requirements (torch etc.) plus
soundfile / scipy / matplotlib; run it with that environment's python, e.g.
    ~/AudioSep/venv/bin/python audiosep_compare.py ../FISC-net-SP-device/data/gut.wav ../FISC-net-SP-device/data/thigh.wav \\
        ../FISC-net-SP-device/data/rec0056_*.wav --audiosep ~/AudioSep --length 300

Unknown options are passed to classify_bs (e.g. --margin 8).
Separated files can be reviewed in the annotator (from the repository root):
    Models/FISC-net/fisc-net/bin/python annotator/server.py --port 8001 \\
        --data Models/BS-Signal-Classifier/data/analysis_audiosep \\
        --reference "Models/BS-Signal-Classifier/data/analysis_audiosep/thigh__stomach_rumble.wav"
"""

import argparse
import csv
import os
import re
import sys
import time

import numpy as np
import soundfile as sf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import resample_poly

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import classify_bs as cb  # noqa: E402

AS_SR = 32000                       # AudioSep works at 32 kHz


# ---------------------------------------------------------------- AudioSep
def load_audiosep(repo, checkpoint, device_name):
    import torch

    repo = os.path.abspath(os.path.expanduser(repo))
    config = os.path.join(repo, "config", "audiosep_base.yaml")
    if not os.path.isfile(config):
        sys.exit(f"{config} is missing or a broken link (the OpenGUT fork replaced it with a link to a Mac path).\n"
                 f"Restore it with:\n  cd {repo} && rm -f config/audiosep_base.yaml && "
                 f"git show 944583f:config/audiosep_base.yaml > config/audiosep_base.yaml")
    ckpt = checkpoint if os.path.isabs(checkpoint) else os.path.join(repo, checkpoint)
    clap = os.path.join(repo, "checkpoint", "music_speech_audioset_epoch_15_esc_89.98.pt")
    for f in (ckpt, clap):
        if not os.path.isfile(f):
            sys.exit(f"checkpoint {f} not found: download it from "
                     f"https://huggingface.co/spaces/Audio-AGI/AudioSep/tree/main/checkpoint")

    # torch >= 2.6 loads with weights_only=True: allow the numpy objects in the checkpoints
    safe = [np.dtype]
    for mod in ("numpy._core.multiarray", "numpy.core.multiarray"):
        try:
            safe.append(getattr(__import__(mod, fromlist=["scalar"]), "scalar"))
            break
        except (ImportError, AttributeError):
            pass
    if hasattr(np, "dtypes"):
        safe.append(np.dtypes.Float64DType)
    if hasattr(torch.serialization, "add_safe_globals"):
        torch.serialization.add_safe_globals(safe)

    if device_name == "auto":
        device_name = ("cuda" if torch.cuda.is_available() else
                       "mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu")
    device = torch.device(device_name)

    cwd = os.getcwd()
    sys.path.insert(0, repo)
    os.chdir(repo)                  # AudioSep opens its CLAP checkpoint with a relative path
    try:
        from pipeline import build_audiosep
        model = build_audiosep(config_yaml=config, checkpoint_path=ckpt, device=device)
    finally:
        os.chdir(cwd)
    print(f"AudioSep loaded on {device}", flush=True)
    return model, device


def query_embedding(model, device, text):
    import torch
    with torch.no_grad():
        return model.query_encoder.get_query_embed(modality="text", text=[text], device=device)


def separate(model, device, cond, x16, chunk_s, overlap_s, target_dbfs):
    """Separated version of x16 (16 kHz), in the same units as x16.

    The input is scaled to target_dbfs RMS (AudioSep was trained on normal
    loudness; the body mic is much quieter) and the output scaled back.
    Processed in chunks with linear cross-fades."""
    import torch

    rms = np.sqrt(np.mean(x16 ** 2)) + 1e-12
    gain = 10 ** (target_dbfs / 20) / rms
    x = resample_poly(x16 * gain, AS_SR // cb.SR, 1).astype(np.float32)
    n, c, o = len(x), int(chunk_s * AS_SR), int(overlap_s * AS_SR)
    out, weight = np.zeros(n), np.zeros(n)
    starts = list(range(0, max(n - o, 1), c - o))
    for k, s in enumerate(starts):
        seg = x[s:s + c]
        with torch.no_grad():
            y = model.ss_model({"mixture": torch.from_numpy(seg)[None, None].to(device),
                                "condition": cond})["waveform"]
        y = y.squeeze().float().cpu().numpy()[:len(seg)]
        w = np.ones(len(seg))
        if s > 0:
            w[:o] = np.linspace(0, 1, o)[:len(seg)]
        if s + c < n:
            w[-o:] = np.minimum(w[-o:], np.linspace(1, 0, o))
        out[s:s + len(y)] += y * w[:len(y)]
        weight[s:s + len(y)] += w[:len(y)]
        if len(starts) > 20 and k % 20 == 0:
            print(f"    chunk {k + 1}/{len(starts)}", flush=True)
    out /= np.maximum(weight, 1e-6)
    return resample_poly(out, 1, AS_SR // cb.SR)[:len(x16)] / gain


# ---------------------------------------------------------------- analysis
def read(path, start, length):
    info = sf.info(path)
    a = int(start * info.samplerate)
    frames = -1 if length is None else int(length * info.samplerate)
    y, sr = sf.read(path, start=a, frames=frames, always_2d=True)
    if sr != cb.SR:
        g = np.gcd(sr, cb.SR)
        y = resample_poly(y, cb.SR // g, sr // g, axis=0)
    return (y[:, 1], y[:, 0]) if y.shape[1] > 1 else (y[:, 0], None)


def threshold_of(body, args):
    level = cb.level_db(cb.bandpass(body))[int(args.skip_start * cb.FPS):]
    return float(np.percentile(level, 99) + args.margin)


def spans_mask(rows, n, which):
    m = np.zeros(n, bool)
    for r in rows:
        if which(r):
            m[int(r["start_s"] * cb.SR):int(r["end_s"] * cb.SR)] = True
    return m


def level_change(orig_bp, sep_bp, mask):
    if mask.sum() < cb.SR * 0.01:
        return float("nan")
    return float(10 * np.log10((np.mean(sep_bp[mask] ** 2) + 1e-20) / (np.mean(orig_bp[mask] ** 2) + 1e-20)))


def overlap_share(a, b):
    """Share of events in a that overlap any event in b."""
    if not a:
        return float("nan")
    hits = sum(any(e["start_s"] < f["end_s"] and f["start_s"] < e["end_s"] for f in b) for e in a)
    return hits / len(a)


def slug(q):
    return re.sub(r"[^a-z0-9]+", "_", q.lower()).strip("_")


def write_events(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["start_s"])
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})


def plot(name, body, ambient, results, t0, length, out, offset):
    """Waveform + spectrogram of the original and each separated signal."""
    a, b = int(t0 * cb.SR), int((t0 + length) * cb.SR)
    if a >= len(body):
        return
    sigs = [("original", body, results[0]["orig_rows"])] + [(r["query"], r["sep"], r["sep_rows"]) for r in results]
    bp = [cb.bandpass(s, (80, 2000))[a:b] for _, s, _ in sigs]
    lim = max(np.abs(bp[0]).max(), 1e-9) * 1.05
    t = offset + t0 + np.arange(len(bp[0])) / cb.SR
    fig, axes = plt.subplots(2 * len(sigs), 1, figsize=(14, 2.6 * len(sigs)), sharex=True)
    for i, ((label, s, rows), y) in enumerate(zip(sigs, bp)):
        ax = axes[2 * i]
        if ambient is not None:
            ax.plot(t, cb.bandpass(ambient, (80, 2000))[a:b], color="tab:blue", lw=0.4, alpha=0.6)
        ax.plot(t, y, color="tab:red", lw=0.4)
        ax.set_ylim(-lim, lim)
        ax.set_ylabel(label[:18], fontsize=8)
        sx = axes[2 * i + 1]
        sx.specgram(s[a:b], NFFT=1024, Fs=cb.SR, noverlap=896, xextent=(t[0], t[-1]), cmap="viridis")
        sx.set_ylim(0, 1500)
        sx.set_ylabel("Hz", fontsize=8)
        for r in rows:
            if r["rejected"] or r["end_s"] < t0 or r["start_s"] > t0 + length:
                continue
            for x in (ax, sx):
                x.axvspan(offset + r["start_s"], offset + r["end_s"], color=cb.COLORS[r["type"]], alpha=0.25, lw=0)
        ax.text(0.003, 0.9, f"{label}: {sum(not r['rejected'] for r in rows)} BS (whole segment)",
                transform=ax.transAxes, fontsize=8, va="top")
    axes[-1].set_xlabel("time in recording (s)")
    fig.suptitle(f"{name}: body (red) and ambient (blue), same scale as the original; BS shaded by type")
    plt.tight_layout()
    plt.savefig(os.path.join(out, f"{name}_compare.png"), dpi=90)
    plt.close(fig)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="+")
    ap.add_argument("--audiosep", required=True, help="Folder of the AudioSep clone")
    ap.add_argument("--checkpoint", default="checkpoint/audiosep_base_4M_steps.ckpt",
                    help="Separation checkpoint (relative to --audiosep or absolute)")
    ap.add_argument("--query", action="append", help="Text query; repeat for several "
                    "(default: 'stomach rumble' and 'gurgling')")
    ap.add_argument("--reference", default=os.path.join(cb.DEVICE_DIR, "data", "thigh.wav"),
                    help="Still-thigh recording for the thresholds ('none' for the relative threshold)")
    ap.add_argument("--start", type=float, default=0.0, help="Start of the analysed segment, s")
    ap.add_argument("--length", type=float, default=None, help="Length of the analysed segment, s (default all)")
    ap.add_argument("--chunk", type=float, default=10.0, help="AudioSep chunk, s")
    ap.add_argument("--overlap", type=float, default=1.0, help="Chunk cross-fade, s")
    ap.add_argument("--target-dbfs", type=float, default=-25.0, help="RMS level the input is scaled to for AudioSep")
    ap.add_argument("--device", default="auto", help="auto, cuda, mps or cpu")
    ap.add_argument("--plot-start", type=float, default=None,
                    help="Plot from this time within the segment, s (default: the 10 s with the most BS)")
    ap.add_argument("--plot-length", type=float, default=10.0)
    ap.add_argument("--force", action="store_true", help="Separate again even if the output WAV exists")
    ap.add_argument("--out", default="data/analysis_audiosep")
    own, rest = ap.parse_known_args()
    args = cb.make_parser().parse_args(["_"] + rest)
    if args.click_db is not None and args.click_db < 0:
        args.click_db = None
    queries = own.query or ["stomach rumble", "gurgling"]
    os.makedirs(own.out, exist_ok=True)

    model = device = None
    conds = {}

    def separated(name, body, ambient, q):
        """Separated body for (recording, query); cached as a WAV in --out."""
        nonlocal model, device
        path = os.path.join(own.out, f"{name}__{slug(q)}.wav")
        if os.path.isfile(path) and not own.force:
            y, _ = sf.read(path, always_2d=True)
            if len(y) == len(body):
                return y[:, -1]
        if model is None:
            model, device = load_audiosep(own.audiosep, own.checkpoint, own.device)
        if q not in conds:
            conds[q] = query_embedding(model, device, q)
        t = time.time()
        sep = separate(model, device, conds[q], body, own.chunk, own.overlap, own.target_dbfs)
        print(f"  separated '{q}' in {time.time() - t:.0f} s", flush=True)
        stereo = np.stack([ambient if ambient is not None else np.zeros_like(sep), sep], axis=1)
        sf.write(path, stereo, cb.SR, subtype="FLOAT")
        return sep

    # thresholds: original reference and the reference separated with each query
    ref = None if own.reference.lower() == "none" else own.reference
    thr = {None: None}
    if ref:
        ref_body, ref_amb = read(ref, 0, None)
        thr[None] = threshold_of(ref_body, args)
        print(f"threshold original: {thr[None]:.1f} dB from {ref}")
        ref_name = os.path.splitext(os.path.basename(ref))[0]
        for q in queries:
            thr[q] = threshold_of(separated(ref_name, ref_body, ref_amb, q), args)
            print(f"threshold '{q}': {thr[q]:.1f} dB")
    else:
        thr.update({q: None for q in queries})
        print("no reference: relative threshold (10 dB over the running background)")

    table = []
    for path in own.recordings:
        name = os.path.splitext(os.path.basename(path))[0]
        if own.start or own.length:
            name += f"_{own.start:g}s" + (f"+{own.length:g}s" if own.length else "")
        print(f"\n{name}", flush=True)
        body, ambient = read(path, own.start, own.length)
        orig = cb.detect(body, ambient, args, thr[None])["rows"]
        orig_kept = [r for r in orig if not r["rejected"]]
        orig_bp = cb.bandpass(body)
        bs_mask = spans_mask(orig, len(body), lambda r: not r["rejected"])
        noise_mask = spans_mask(orig, len(body), lambda r: r["rejected"] in ("ambient", "click"))
        skip = np.zeros(len(body), bool)
        skip[:int(args.skip_start * cb.SR)] = True
        bg_mask = ~(spans_mask(orig, len(body), lambda r: True) | skip)
        minutes = len(body) / cb.SR / 60

        results = []
        for q in queries:
            sep = separated(name, body, ambient, q)
            rows = cb.detect(sep, ambient, args, thr[q])["rows"]
            kept = [r for r in rows if not r["rejected"]]
            write_events(os.path.join(own.out, f"{name}__{slug(q)}_bs_events.csv"), rows)
            listen = np.stack([cb.bandpass(body, (80, 2000)), cb.bandpass(sep, (80, 2000))], axis=1)
            sf.write(os.path.join(own.out, f"{name}__{slug(q)}_listen.wav"),
                     listen / max(np.abs(listen).max(), 1e-9) * 0.9, cb.SR)
            sep_bp = cb.bandpass(sep)
            d_bs = level_change(orig_bp, sep_bp, bs_mask)
            d_bg = level_change(orig_bp, sep_bp, bg_mask)
            row = {"recording": name, "query": q, "minutes": minutes,
                   "bs_original": len(orig_kept), "bs_separated": len(kept),
                   "per_min_original": len(orig_kept) / minutes, "per_min_separated": len(kept) / minutes,
                   "kept_share": overlap_share(orig_kept, kept), "new_share": 1 - overlap_share(kept, orig_kept)
                   if kept else float("nan"),
                   "events_db": d_bs, "background_db": d_bg, "noise_db": level_change(orig_bp, sep_bp, noise_mask),
                   "contrast_gain_db": d_bs - d_bg}
            for t in cb.TYPES:
                row[f"{t}_orig"] = sum(r["type"] == t for r in orig_kept)
                row[f"{t}_sep"] = sum(r["type"] == t for r in kept)
            table.append(row)
            results.append({"query": q, "sep": sep, "sep_rows": rows, "orig_rows": orig})

        # plot the requested 10 s, or the busiest one
        if own.plot_start is not None:
            p0 = own.plot_start
        else:
            starts = np.array([r["start_s"] for r in orig_kept])
            if len(starts):
                counts = [((starts >= s) & (starts < s + own.plot_length)).sum() for s in starts]
                p0 = max(0.0, float(starts[int(np.argmax(counts))]) - 0.5)
            else:
                p0 = args.skip_start
        plot(name, body, ambient, results, p0, own.plot_length, own.out, own.start)

    with open(os.path.join(own.out, "comparison.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        for r in table:
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})

    print(f"\n{'recording':28s} {'query':16s} {'BS/min':>13s} {'kept':>5s} {'new':>5s} "
          f"{'events':>7s} {'backgr':>7s} {'noise':>7s} {'contrast':>8s}")
    print(f"{'':28s} {'':16s} {'orig -> sep':>13s} {'%':>5s} {'%':>5s} {'dB':>7s} {'dB':>7s} {'dB':>7s} {'dB':>8s}")
    for r in table:
        pct = lambda v: "  -" if v != v else f"{100 * v:5.0f}"   # noqa: E731
        db = lambda v: "     -" if v != v else f"{v:7.1f}"       # noqa: E731
        print(f"{r['recording'][:28]:28s} {r['query'][:16]:16s} {r['per_min_original']:5.1f} -> "
              f"{r['per_min_separated']:5.1f} {pct(r['kept_share'])} {pct(r['new_share'])} {db(r['events_db'])} "
              f"{db(r['background_db'])} {db(r['noise_db'])} {db(r['contrast_gain_db']):>8s}")
    print(f"\nkept = original BS still found after separation; new = BS found only after separation\n"
          f"events / backgr / noise = level change by separation inside original BS, between events, and inside\n"
          f"events rejected as ambient noise or clicks; contrast = events - background (positive = BS stand out more)\n"
          f"Results, WAVs and plots in {own.out}")


if __name__ == "__main__":
    main()
