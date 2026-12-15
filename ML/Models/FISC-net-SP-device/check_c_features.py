"""
Checks the C feature extraction against the Python one on real audio.

The start of the data-2 test recording is converted to 16-bit 8 kHz PCM
and fed to both: firmware/bs_features.c (compiled for this machine with
gcc) and device_features.py. Compared for every full second: the log-Mel
frames, the background level, and the int8 model input.

bs_feature_tables.h is regenerated first, so this also confirms that the
header matches the current model.

Usage (from this folder, in the FISC-net TensorFlow environment):
    ../FISC-net/fisc-net/bin/python export_device.py          # first
    ../FISC-net/fisc-net/bin/python check_c_features.py
    ../FISC-net/fisc-net/bin/python check_c_features.py --seconds 300
"""

import argparse
import os
import shutil
import subprocess
import tempfile

import numpy as np
import librosa

import device_settings
import device_features
import make_feature_tables
import settings
from settings import sed

FIRMWARE_DIR = os.path.join(device_settings.HERE, "firmware")
BLOCK_FRAMES = int(round(device_settings.FLOOR_UPDATE_SEC / sed.FRAME_DURATION))   # frames per second


def run_c(pcm, work_dir, tables_path, clip_frames):
    """[(logmel (100, 40), background level, model input (clip_frames, 40))] per full second."""
    exe, pcm_path, out_path = (os.path.join(work_dir, n) for n in ("test_host", "input.pcm", "output.bin"))
    # Built from copies, so that the C code picks up the given tables header.
    for name in ("bs_features.c", "bs_features.h", "test_host.c"):
        shutil.copy(os.path.join(FIRMWARE_DIR, name), work_dir)
    shutil.copy(tables_path, os.path.join(work_dir, "bs_feature_tables.h"))
    subprocess.run(["gcc", "-O2", "-std=c99", "-Wall", "-Wextra", "-o", exe,
                    os.path.join(work_dir, "bs_features.c"), os.path.join(work_dir, "test_host.c"), "-lm"],
                   check=True)
    pcm.tofile(pcm_path)
    subprocess.run([exe, pcm_path, out_path], check=True)

    record = np.dtype([("logmel", np.float32, (BLOCK_FRAMES, settings.N_MELS)), ("floor", np.float32),
                       ("clip", np.int8, (clip_frames, settings.N_MELS))])
    return np.fromfile(out_path, dtype=record)


def compare(stats, input_scale, input_zero_point, seconds=60.0, recording="record_080524001_1",
            tables_path=make_feature_tables.TABLES_FILE, clip_frames=settings.N_FRAMES):
    """Print the largest differences; returns True if the model inputs agree within 1 step."""
    y, _ = librosa.load(os.path.join(device_settings.DATA2_ROOT, f"{recording}.wav"), sr=sed.SAMPLE_RATE,
                        mono=True, duration=seconds)
    pcm = np.clip(np.round(y * 32768.0), -32768, 32767).astype(np.int16)

    logmel = device_features.logmel_from_samples(pcm.astype(np.float32) / 32768.0)
    normalized = device_features.subtract_floor(logmel)
    quantized = np.clip(np.round((normalized - stats["mean"]) / stats["std"] / input_scale) + input_zero_point,
                        -128, 127).astype(np.int8)

    with tempfile.TemporaryDirectory() as work_dir:
        c_out = run_c(pcm, work_dir, tables_path, clip_frames)

    block, blocks_per_clip = BLOCK_FRAMES, clip_frames // BLOCK_FRAMES
    logmel_diff, floor_diff, input_diff = [], [], []
    for k, row in enumerate(c_out):
        frames = slice(k * block, (k + 1) * block)
        logmel_diff.append(np.abs(row["logmel"] - logmel[frames]).max())
        floor_diff.append(abs(row["floor"] - (logmel[frames] - normalized[frames]).mean()))
        if k >= blocks_per_clip - 1:      # the first model input is ready once a whole clip is captured
            expected = quantized[(k + 1 - blocks_per_clip) * block:(k + 1) * block].astype(np.int16)
            input_diff.append(np.abs(row["clip"].astype(np.int16) - expected))
    input_diff = np.stack(input_diff)

    print(f"{recording}: {len(c_out)} s compared ({len(input_diff)} model inputs)")
    print(f"  log-Mel frames     largest difference {max(logmel_diff):.5f} (log10 units)")
    print(f"  background level   largest difference {max(floor_diff):.5f}")
    print(f"  int8 model input   {100.0 * (input_diff == 0).mean():.2f}% identical, "
          f"largest difference {int(input_diff.max())} step(s)")
    ok = int(input_diff.max()) <= 1
    print("  RESULT:", "C matches Python" if ok else "MISMATCH")
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=60.0, help="How much of the test recording to compare")
    args = parser.parse_args()
    stats, scale, zero_point = make_feature_tables.model_constants()
    make_feature_tables.write_tables(stats, scale, zero_point)
    make_feature_tables.refresh_benchmark_folder()
    raise SystemExit(0 if compare(stats, scale, zero_point, args.seconds) else 1)
