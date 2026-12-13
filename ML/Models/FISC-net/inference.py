"""
Runs the trained (or quantized) FISC-Netv1 model on a new .wav
recording: slides a fixed-length window across the signal, classifies
each window as bowel_sound / no_bowel_sound, and band-pass filters the
positively classified segments using the paper's bowel-sound filter
(6th-order Butterworth, 20-150 Hz).

Usage:
    python inference.py path/to/recording.wav
    python inference.py path/to/recording.wav --tflite models/fiscnet_qat.tflite
"""

import argparse
import csv
import logging
import os

import numpy as np
import librosa
import soundfile as sf
from scipy.signal import butter, sosfiltfilt
from scipy.ndimage import median_filter
import tensorflow as tf

import config
from preprocessing import audio_clip_to_melspec_image, extract_centered_context

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def bowel_bandpass_filter(y, sr):
    sos = butter(
        config.BUTTERWORTH_ORDER,
        [config.BANDPASS_LOW_HZ, config.BANDPASS_HIGH_HZ],
        btype="bandpass", fs=sr, output="sos",
    )
    return sosfiltfilt(sos, y)


def load_predictor(keras_path=None, tflite_path=None):
    if tflite_path:
        interpreter = tf.lite.Interpreter(model_path=tflite_path)
        interpreter.allocate_tensors()
        in_details = interpreter.get_input_details()
        out_details = interpreter.get_output_details()

        def predict(img_array):
            interpreter.set_tensor(in_details[0]["index"], img_array.astype(np.float32))
            interpreter.invoke()
            return interpreter.get_tensor(out_details[0]["index"])

        return predict

    model = tf.keras.models.load_model(keras_path)

    def predict(img_array):
        return model.predict(img_array, verbose=0)

    return predict


def classify_recording(wav_path, keras_path=None, tflite_path=None):
    """Predict non-overlapping 10 ms frames and retain their timeline."""
    y, sr = librosa.load(wav_path, sr=config.SAMPLE_RATE, mono=True)
    predict = load_predictor(keras_path, tflite_path)
    results = []
    for s_idx in range(0, len(y) - config.FRAME_LENGTH + 1, config.FRAME_HOP_LENGTH):
        y_frame = y[s_idx:s_idx + config.FRAME_LENGTH]
        center_sample = s_idx + config.FRAME_LENGTH // 2
        context = extract_centered_context(y, center_sample)
        img = audio_clip_to_melspec_image(context, sr)
        img_array = np.expand_dims(np.array(img, dtype=np.float32) / 255.0, axis=0)
        pred = predict(img_array)
        score = float(pred[0][0]) if pred.shape[-1] == 1 else float(pred[0][1])
        label = "bowel_sound" if score >= config.FRAME_POSITIVE_THRESHOLD else "no_bowel_sound"
        results.append({"start_sec": round(s_idx / sr, 3),
                        "end_sec": round((s_idx + config.FRAME_LENGTH) / sr, 3),
                        "label": label, "score": round(score, 4),
                        "filtered_audio": bowel_bandpass_filter(y_frame, sr) if label == "bowel_sound" else None})
    results = postprocess_frame_predictions(results)
    return results, sr


def _smooth_binary_runs(labels, min_length, max_gap):
    """Remove short positive runs and bridge small gaps within one recording."""
    labels = np.asarray(labels, dtype=np.int8).copy()
    if max_gap:
        positive = np.flatnonzero(labels)
        for left, right in zip(positive, positive[1:]):
            if 0 < right - left - 1 <= max_gap:
                labels[left:right + 1] = 1
    run_start = None
    for index in range(len(labels) + 1):
        if index < len(labels) and labels[index] and run_start is None:
            run_start = index
        elif (index == len(labels) or not labels[index]) and run_start is not None:
            if index - run_start < min_length:
                labels[run_start:index] = 0
            run_start = None
    return labels


def postprocess_frame_predictions(results):
    """Ficek-style probability smoothing and temporal run filtering."""
    if not results:
        return results
    raw_scores = np.asarray([frame["score"] for frame in results], dtype=np.float32)
    smoothed_scores = median_filter(raw_scores, size=config.PROB_SMOOTH_KERNEL, mode="nearest")
    labels = _smooth_binary_runs(smoothed_scores >= config.FRAME_POSITIVE_THRESHOLD,
                                 config.MIN_POSITIVE_RUN_FRAMES,
                                 config.MAX_NEGATIVE_GAP_FRAMES)
    for frame, raw_score, score, label in zip(results, raw_scores, smoothed_scores, labels):
        frame["raw_score"] = float(raw_score)
        frame["score"] = float(score)
        frame["label"] = "bowel_sound" if label else "no_bowel_sound"
    return results


def recording_prediction(results):
    """Ficek-style max/mean/top-k aggregation after temporal smoothing."""
    if not results:
        return "no_bowel_sound", 0.0, 0
    scores = np.asarray([frame["score"] for frame in results], dtype=np.float32)
    if config.RECORDING_AGGREGATION == "max":
        score = float(np.max(scores))
    elif config.RECORDING_AGGREGATION == "mean":
        score = float(np.mean(scores))
    elif config.RECORDING_AGGREGATION == "topk":
        count = min(config.RECORDING_TOP_K, len(scores))
        score = float(np.mean(np.partition(scores, -count)[-count:]))
    else:
        raise ValueError("RECORDING_AGGREGATION must be max, mean, or topk")
    positive_frames = sum(frame["label"] == "bowel_sound" for frame in results)
    label = "bowel_sound" if (positive_frames and score >= config.RECORDING_POSITIVE_THRESHOLD) else "no_bowel_sound"
    return label, score, positive_frames


def save_filtered_segments(results, sr, out_prefix="filtered_bowel_segment"):
    for i, r in enumerate(results):
        if r["label"] == "bowel_sound" and r["filtered_audio"] is not None:
            out_path = f"{out_prefix}_{i:03d}_{r['start_sec']}s.wav"
            sf.write(out_path, r["filtered_audio"], sr)
            log.info("Wrote filtered bowel-sound segment: %s", out_path)


def save_results_csv(results, recording_label, recording_score, positive_frames, csv_path):
    """Save frame predictions and a final recording-level summary row."""
    columns = ["row_type", "start_sec", "end_sec", "label", "score",
               "raw_score", "positive_frames"]
    with open(csv_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=columns)
        writer.writeheader()
        for frame in results:
            writer.writerow({
                "row_type": "frame", "start_sec": frame["start_sec"],
                "end_sec": frame["end_sec"], "label": frame["label"],
                "score": frame["score"],
                "raw_score": frame.get("raw_score", frame["score"]),
            })
        writer.writerow({
            "row_type": "recording_summary", "label": recording_label,
            "score": recording_score, "positive_frames": positive_frames,
        })
    log.info("Saved prediction results to %s", csv_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wav_path")
    parser.add_argument("--keras", default=None, help="Path to a .keras model (default: models/fiscnet_final.keras)")
    parser.add_argument("--tflite", default=None, help="Path to a .tflite model (overrides --keras)")
    parser.add_argument("--save-filtered", action="store_true", help="Save band-pass filtered positive segments to disk")
    parser.add_argument("--csv", default=None, help="CSV output path (default: <recording>_predictions.csv beside the audio)")
    args = parser.parse_args()

    keras_path = args.keras or (f"{config.MODEL_DIR}/fiscnet_final.keras" if not args.tflite else None)

    results, sr = classify_recording(args.wav_path, keras_path=keras_path, tflite_path=args.tflite)

    for r in results:
        log.info("[%6.3fs - %6.3fs] %-16s score=%.3f", r["start_sec"], r["end_sec"], r["label"], r["score"])

    recording_label, recording_score, positive_frames = recording_prediction(results)
    log.info("Recording prediction: %-16s score=%.3f positive_frames=%d", recording_label, recording_score, positive_frames)

    csv_path = args.csv or os.path.splitext(args.wav_path)[0] + "_predictions.csv"
    save_results_csv(results, recording_label, recording_score, positive_frames, csv_path)

    if args.save_filtered:
        save_filtered_segments(results, sr)
