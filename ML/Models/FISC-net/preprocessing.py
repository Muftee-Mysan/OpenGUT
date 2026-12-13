"""
Turns (raw_audio + CSV metadata) into a folder-per-class dataset of
Mel-spectrogram images, ready for tf.keras.utils.image_dataset_from_directory.

Pipeline:
  1. Read the metadata CSV, group annotated segments by audio file.
  2. For each file, cut fixed-length positive clips centered on labeled
     bowel-sound events, and mine fixed-length negative clips from
     stretches with no labeled event.
  3. Compute a Mel-spectrogram for every clip (Tukey window, per the
     paper) and save it as an RGB PNG under data/features/<class>/.

Run directly:
    python preprocessing.py
"""

import os
import glob
import random
import logging

import numpy as np
import pandas as pd
import librosa
import soundfile as sf
from PIL import Image
import matplotlib.cm as cm

import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

random.seed(config.RANDOM_SEED)
np.random.seed(config.RANDOM_SEED)


# ---------------------------------------------------------------------
# CSV loading
# ---------------------------------------------------------------------
def _resolve_column(df, requested_name, aliases):
    """Find requested_name in df.columns, falling back to case-insensitive
    matches or known aliases. Raises a clear error if nothing matches."""
    cols_lower = {c.lower(): c for c in df.columns}
    candidates = [requested_name] + aliases
    for cand in candidates:
        if cand in df.columns:
            return cand
        if cand.lower() in cols_lower:
            return cols_lower[cand.lower()]
    raise KeyError(
        f"Could not find a column matching '{requested_name}' (tried {candidates}). "
        f"Available columns: {list(df.columns)}. Edit config.py's COL_* constants."
    )


def load_metadata(csv_path=config.METADATA_CSV):
    """Load a combined metadata CSV or the project's paired annotations."""
    if csv_path is None:
        rows = []
        for wav_path in sorted(glob.glob(os.path.join(config.AUDIO_DIR, "*.wav"))):
            filename = os.path.basename(wav_path)
            annotation_path = os.path.splitext(wav_path)[0] + ".csv"
            try:
                ann = pd.read_csv(annotation_path)
                start_col = _resolve_column(ann, config.COL_START, ["start", "onset", "begin", "start_s", "t_start"])
                end_col = _resolve_column(ann, config.COL_END, ["end", "offset", "stop", "end_s", "t_end"])
                label_col = _resolve_column(ann, config.COL_LABEL, ["class", "event", "type", "category"])
            except (OSError, pd.errors.ParserError, KeyError) as exc:
                log.warning("Could not read annotations for '%s': %s", filename, exc)
                continue
            # Empty annotation files are valid recordings with no labeled
            # bowel event. Keep a harmless placeholder so groupby processes
            # the recording and whole-file mode assigns no_bowel_sound.
            if ann.empty:
                rows.append({"filename": filename, "start_time": 0.0, "end_time": 1e-9, "label": None})
                continue
            rows.extend({"filename": filename, "start_time": start, "end_time": end, "label": label}
                        for start, end, label in ann[[start_col, end_col, label_col]].itertuples(index=False, name=None))
        df = pd.DataFrame(rows, columns=["filename", "start_time", "end_time", "label"])
    else:
        df = pd.read_csv(csv_path)
        col_filename = _resolve_column(df, config.COL_FILENAME, ["file", "audio_file", "wav", "recording"])
        col_start = _resolve_column(df, config.COL_START, ["start", "onset", "begin", "start_s", "t_start"])
        col_end = _resolve_column(df, config.COL_END, ["end", "offset", "stop", "end_s", "t_end"])
        col_label = _resolve_column(df, config.COL_LABEL, ["class", "event", "type", "category"])
        df = df.rename(columns={
            col_filename: "filename", col_start: "start_time", col_end: "end_time", col_label: "label",
        })[["filename", "start_time", "end_time", "label"]]

    df["start_time"] = pd.to_numeric(df["start_time"], errors="coerce")
    df["end_time"] = pd.to_numeric(df["end_time"], errors="coerce")
    df = df.dropna(subset=["start_time", "end_time"])
    df = df[df["end_time"] > df["start_time"]].reset_index(drop=True)

    log.info("Loaded %d annotated segments across %d files", len(df), df["filename"].nunique())
    return df


def _is_positive(label):
    if pd.isna(label):
        return False
    label_norm = str(label).strip().lower()
    return label_norm in {str(v).lower() for v in config.POSITIVE_LABEL_VALUES}


# ---------------------------------------------------------------------
# Clip mining
# ---------------------------------------------------------------------
def _find_audio_path(filename):
    """Locate the wav file for a CSV row, tolerating missing extensions
    or files nested in subfolders of AUDIO_DIR."""
    candidates = [
        os.path.join(config.AUDIO_DIR, filename),
        os.path.join(config.AUDIO_DIR, filename if filename.lower().endswith(".wav") else filename + ".wav"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    matches = glob.glob(os.path.join(config.AUDIO_DIR, "**", os.path.basename(filename) + "*"), recursive=True)
    if matches:
        return matches[0]
    return None


def _overlaps_positive(start, end, positive_intervals):
    return any(start < pos_end and end > pos_start for pos_start, pos_end in positive_intervals)


def mine_frames_for_file(filename, segments_df):
    """Return 10 ms frames; bowel-event frames have an extra 5 ms-offset copy."""
    audio_path = _find_audio_path(filename)
    if audio_path is None:
        log.warning("Audio file not found for '%s' -- skipping its %d annotation(s)", filename, len(segments_df))
        return []

    duration = librosa.get_duration(path=audio_path)
    if duration < config.FRAME_DURATION:
        return []
    positive_rows = segments_df[segments_df["label"].apply(_is_positive)]
    positive_intervals = list(zip(positive_rows["start_time"], positive_rows["end_time"]))
    max_start = int(round((duration - config.FRAME_DURATION) * config.SAMPLE_RATE))
    starts = set(range(0, max_start + 1, config.FRAME_HOP_LENGTH))
    starts.add(max_start)

    # Add the 50%-overlap grid only if its frame intersects a BS annotation.
    for start_sample in range(config.POSITIVE_FRAME_HOP_LENGTH, max_start + 1,
                              config.FRAME_HOP_LENGTH):
        start = start_sample / config.SAMPLE_RATE
        if _overlaps_positive(start, start + config.FRAME_DURATION, positive_intervals):
            starts.add(start_sample)

    frames = []
    for start_sample in sorted(starts):
        start = start_sample / config.SAMPLE_RATE
        end = start + config.FRAME_DURATION
        label = "bowel_sound" if _overlaps_positive(start, end, positive_intervals) else "no_bowel_sound"
        frames.append((audio_path, start, end, label))
    return frames


# ---------------------------------------------------------------------
# Feature extraction (Mel-spectrogram -> RGB image)
# ---------------------------------------------------------------------
def audio_clip_to_melspec_image(y, sr):
    """Computes a Mel-spectrogram (Tukey window, per the paper) and
    renders it as an RGB image array in [0, 255], resized to IMG_SIZE."""
    if len(y) < config.CONTEXT_LENGTH:
        y = np.pad(y, (0, config.CONTEXT_LENGTH - len(y)))
    else:
        y = y[: config.CONTEXT_LENGTH]

    mel = librosa.feature.melspectrogram(
        y=y, sr=sr,
        n_fft=config.N_FFT,
        hop_length=config.HOP_LENGTH,
        n_mels=config.N_MELS,
        window=config.WINDOW,
        power=2.0,
    )
    mel_db = librosa.power_to_db(mel, ref=np.max)
    mel_norm = (mel_db - mel_db.min()) / (mel_db.max() - mel_db.min() + 1e-8)

    rgba = cm.magma(mel_norm)          # colormap -> RGBA in [0, 1]
    rgb = (rgba[:, :, :3] * 255).astype(np.uint8)

    img = Image.fromarray(rgb).resize(config.IMG_SIZE, Image.BILINEAR)
    return img



def extract_centered_context(y, center_sample):
    """Return a zero-padded CONTEXT_LENGTH window centered on one frame."""
    left = center_sample - config.CONTEXT_LENGTH // 2
    right = left + config.CONTEXT_LENGTH
    pad_left = max(0, -left)
    pad_right = max(0, right - len(y))
    context = y[max(0, left):min(len(y), right)]
    return np.pad(context, (pad_left, pad_right))

def build_feature_dataset():
    """Extract frame features and record their source recording/timing."""
    df = load_metadata()
    for class_name in config.CLASS_NAMES:
        class_dir = os.path.join(config.FEATURES_DIR, class_name)
        os.makedirs(class_dir, exist_ok=True)
        if config.CLEAR_FEATURES_BEFORE_BUILD:
            for image_path in glob.glob(os.path.join(class_dir, "*.png")):
                os.remove(image_path)

    counters = {c: 0 for c in config.CLASS_NAMES}
    manifest_rows = []
    for filename, seg_df in df.groupby("filename"):
        frames = mine_frames_for_file(filename, seg_df)
        if not frames:
            continue
        try:
            y, sr = librosa.load(frames[0][0], sr=config.SAMPLE_RATE, mono=True)
        except Exception as exc:
            log.warning("Could not read '%s': %s -- skipping", frames[0][0], exc)
            continue
        for _, start, end, label in frames:
            center_sample = int(round(((start + end) / 2.0) * sr))
            context = extract_centered_context(y, center_sample)
            img = audio_clip_to_melspec_image(context, sr)
            out_path = os.path.join(config.FEATURES_DIR, label,
                f"{os.path.splitext(os.path.basename(filename))[0]}_{counters[label]:05d}.png")
            img.save(out_path)
            manifest_rows.append({"path": os.path.relpath(out_path, config.FEATURES_DIR),
                                  "recording": os.path.basename(filename), "start_sec": start,
                                  "end_sec": end, "label": label})
            counters[label] += 1

    pd.DataFrame(manifest_rows, columns=["path", "recording", "start_sec", "end_sec", "label"]).to_csv(
        config.FRAME_MANIFEST, index=False)
    log.info("Feature extraction complete: %s", counters)
    return counters


if __name__ == "__main__":
    build_feature_dataset()
