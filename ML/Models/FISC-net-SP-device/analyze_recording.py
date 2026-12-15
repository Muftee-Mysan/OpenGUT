"""
Runs recordings through the same pipeline as the board (device features
with "floor" normalisation, then the int8 model) and shows what it
detects, to check recordings collected with the device.

For each recording it writes, into the output folder:
    <name>_scores.png   model input (log-Mel) and frame scores over time,
                        with the threshold and the detected events marked
    <name>_scores.csv   one row per 10 ms frame: time, score, detected
and prints a summary with the detected events.

Stereo recordings: the board's detector listens to the right microphone
only (firmware-local branch, main.c), so that is the default here; use
--channel left or --channel average to look at the others. The left
microphone faces away from the body (ambient); --ambient-veto DB drops
each detected event during at least half of which it is DB or more above
its background (outside sounds, handling); the plot marks those times in
blue.

Detection: a frame is positive when its score reaches --threshold;
--low turns on hysteresis (frames down to --low join a positive run that
reaches --threshold). Without these options the thresholds tuned on the
data-2 validation recording are used. The first --skip-start seconds are
ignored: right after the start the filter and the background estimate
are still settling, and the scores there are not meaningful.

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python analyze_recording.py collected_data/REC2.WAV collected_data/REC8.WAV
    ../FISC-net/fisc-net/bin/python analyze_recording.py collected_data/*.WAV --threshold 0.8
    ../FISC-net/fisc-net/bin/python analyze_recording.py collected_data/REC8.WAV --model 2s --skip-start 2
    ../FISC-net/fisc-net/bin/python analyze_recording.py collected_data/REC2.WAV --channel left
    ../FISC-net/fisc-net/bin/python analyze_recording.py data/rec0021_*.wav --ambient-veto 4
"""

import argparse
import json
import os

import numpy as np
import librosa
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import butter, sosfiltfilt

import device_settings
import device_features
import scoring
import inference as sed_inference    # BS-SED-UNet/inference.py

# Model variants: folder, int8 model with float input / output, clip length in frames.
MODELS = {"1s": ("models_floor_1s", "ei_fiscnet_sp_1s_int8.tflite", 100),
          "2s": ("models_floor", "ei_fiscnet_sp_int8.tflite", 200)}
BLOCK_FRAMES = 100                   # the device makes a new model input every second


def frame_scores(predict, normalized, stats, clip_frames):
    """Frame scores as the device makes them: a new clip of the last
    clip_frames frames every second; frames covered by two clips get the
    average, as in the Python evaluation."""
    n = len(normalized)
    total, count = np.zeros(n), np.zeros(n)
    starts = list(range(0, n - clip_frames + 1, BLOCK_FRAMES))
    if not starts:
        return np.full(n, np.nan)
    probs = predict(scoring.standardize(np.stack([normalized[s:s + clip_frames] for s in starts]), stats))
    for start, clip_probs in zip(starts, probs):
        total[start:start + clip_frames] += clip_probs
        count[start:start + clip_frames] += 1
    return np.where(count > 0, total / np.maximum(count, 1), np.nan)


def load_channel(path, channel):
    """8 kHz audio of one microphone (stereo files) or of the only one (mono),
    and the ambient (left) microphone of stereo files, else None."""
    y, _ = librosa.load(path, sr=8000, mono=False)
    if y.ndim == 1:
        return y, None
    return {"left": y[0], "right": y[1], "average": y.mean(axis=0)}[channel], y[0]


def ambient_veto(ambient, n_frames, rise_db):
    """Frames (10 ms) where the ambient microphone is louder than its own
    background by rise_db or more in the bowel-sound band, widened by 50 ms
    on each side. Subtracting the ambient signal from the body signal does
    not work on this device (the two are barely coherent, about 0.2 at
    80-1000 Hz), but the ambient level still shows when a sound came from
    outside the body or the device was handled."""
    band = butter(4, [80, 1000], btype="bandpass", fs=8000, output="sos")
    x = sosfiltfilt(band, ambient)
    x = np.pad(x, (0, max(0, n_frames * 80 - len(x))))[:n_frames * 80]
    level = 10 * np.log10(np.convolve((x.reshape(n_frames, 80) ** 2).mean(axis=1), np.ones(5) / 5, "same") + 1e-14)
    loud = level - np.median(level) >= rise_db
    return np.convolve(loud, np.ones(11), "same") > 0


def analyze(path, model_name, thresholds, skip_start, out_dir, channel="right", veto_db=None):
    model_dir, tflite_name, clip_frames = (os.path.join(device_settings.HERE, MODELS[model_name][0]),
                                           *MODELS[model_name][1:])
    stats = scoring.load_norm_stats(os.path.join(model_dir, "norm_stats.npz"))
    predict = scoring.tflite_predictor(os.path.join(model_dir, tflite_name))

    y, ambient = load_channel(path, channel)
    normalized = device_features.subtract_floor(device_features.logmel_from_samples(y))
    raw = frame_scores(predict, normalized, stats, clip_frames)
    scored = ~np.isnan(raw)
    scored[:int(round(skip_start * 100))] = False
    _, labels = sed_inference.postprocess(np.nan_to_num(raw), thresholds)
    labels = labels.astype(bool) & scored
    vetoed = np.zeros(len(raw), dtype=bool)
    if veto_db is not None and ambient is not None:
        vetoed = ambient_veto(ambient, len(raw), veto_db)
        n_before = len(sed_inference.events_from_labels(labels))
        # an event is kept or dropped whole (cutting it would turn one event
        # into several): dropped when the ambient microphone was loud for at
        # least half of it
        for start, end in sed_inference.events_from_labels(labels):
            if vetoed[start:end].mean() >= 0.5:
                labels[start:end] = False
    events = sed_inference.events_from_labels(labels)

    name = os.path.splitext(os.path.basename(path))[0]
    t = np.arange(len(raw)) / 100.0
    np.savetxt(os.path.join(out_dir, f"{name}_scores.csv"),
               np.column_stack([t, np.nan_to_num(raw, nan=-1), labels, vetoed]),
               fmt=["%.2f", "%.4f", "%d", "%d"], delimiter=",", header="time_s,score,detected,ambient_veto",
               comments="")

    fig, (top, bottom) = plt.subplots(2, 1, figsize=(16, 6), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    top.imshow(normalized.T, origin="lower", aspect="auto", extent=[0, len(raw) / 100, 0, 40], cmap="magma")
    top.set_ylabel("Mel band (0-2 kHz)")
    top.set_title(f"{name}: model input ({model_name} model, {channel} microphone)")
    bottom.plot(t, raw, lw=0.7, label="frame score")
    bottom.axhline(thresholds["frame"], color="r", ls="--", lw=0.8, label=f"threshold {thresholds['frame']}")
    if thresholds.get("low") is not None:
        bottom.axhline(thresholds["low"], color="orange", ls=":", lw=0.8, label=f"low threshold {thresholds['low']}")
    for start, end in events:
        bottom.axvspan(start / 100, end / 100, color="r", alpha=0.25)
    for i, (start, end) in enumerate(sed_inference.events_from_labels(vetoed)):
        bottom.axvspan(start / 100, end / 100, ymin=0.9, color="tab:blue", alpha=0.5,
                       label=f"ambient mic +{veto_db:g} dB (vetoed)" if i == 0 else None)
    if skip_start:
        bottom.axvspan(0, skip_start, color="grey", alpha=0.2, label=f"ignored first {skip_start:g} s")
    bottom.set_ylim(0, 1.02)
    bottom.set_xlim(0, len(raw) / 100)
    bottom.set_xlabel("time (s)")
    bottom.set_ylabel("score")
    bottom.legend(loc="upper right", fontsize=8)
    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, f"{name}_scores.png"), dpi=90)
    plt.close(fig)

    valid = raw[scored]
    print(f"{name} ({channel} microphone): {len(y) / 8000:.1f} s, {len(events)} detected event(s), "
          f"{int(labels.sum())} detected frame(s) of 10 ms")
    if veto_db is not None and ambient is not None:
        print(f"    ambient veto (+{veto_db:g} dB): {vetoed[scored].mean() * 100:.0f}% of the time vetoed; "
              f"{n_before} event(s) before the veto")
    print(f"    frame scores: median {np.median(valid):.2f}, 90th percentile {np.percentile(valid, 90):.2f}, "
          f"max {valid.max():.2f}; frames >= 0.5: {(valid >= 0.5).sum()}, >= 0.8: {(valid >= 0.8).sum()}, "
          f">= 0.95: {(valid >= 0.95).sum()}")
    for start, end in events:
        print(f"    event {start / 100:7.2f} - {end / 100:7.2f} s   peak score {raw[start:end].max():.3f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("recordings", nargs="+", help="Audio files (any sample rate, mono or stereo)")
    parser.add_argument("--channel", default="right", choices=["right", "left", "average"],
                        help="Microphone of a stereo file (default right, as the board's detector)")
    parser.add_argument("--ambient-veto", type=float, default=None, metavar="DB",
                        help="Stereo files: drop events during at least half of which the ambient (left) "
                             "microphone is DB or more above its background, e.g. 4")
    parser.add_argument("--model", default="1s", choices=sorted(MODELS), help="1s (nRF52840) or 2s (nRF5340)")
    parser.add_argument("--threshold", type=float, default=None, help="Score a frame must reach to count")
    parser.add_argument("--low", type=float, default=None, help="Hysteresis: lower threshold to extend a run")
    parser.add_argument("--skip-start", type=float, default=1.0, help="Seconds at the start to ignore (default 1)")
    parser.add_argument("--out", default=os.path.join(device_settings.HERE, "collected_data", "analysis"),
                        help="Output folder for the plots and CSV files")
    args = parser.parse_args()

    with open(os.path.join(device_settings.HERE, MODELS[args.model][0], "thresholds_ptq.json")) as f:
        thresholds = json.load(f)
    if args.threshold is not None:
        thresholds.update({"frame": args.threshold, "low": args.low, "kernel": 1, "min_run": 1, "max_gap": 0})
    os.makedirs(args.out, exist_ok=True)
    print(f"Model {args.model}; threshold {thresholds['frame']}, low {thresholds['low']}; "
          f"first {args.skip_start:g} s ignored; plots and CSV files in {args.out}\n")
    for path in args.recordings:
        analyze(path, args.model, thresholds, args.skip_start, args.out, args.channel, args.ambient_veto)
