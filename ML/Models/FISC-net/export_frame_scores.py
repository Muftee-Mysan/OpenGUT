"""
Exports FISC-Netv1's raw per-frame bowel-sound scores for the val/test
recordings of Models/BS-SED-UNet, so both models can be scored with the
same metrics and post-processing (BS-SED-UNet/compare_fiscnet.py).

Scores are computed exactly as inference.py does (410 ms centred context
-> Mel image -> model, one score per 10 ms frame), but batched and before
FISC-net's own smoothing. It also recomputes FISC-net's train/val/test
split from data/features/frames.csv (same code as train.py) and records
which BS-SED-UNet val/test recordings FISC-net was trained on, so the
comparison can exclude them.

Run inside the fisc-net environment, from this folder:
    fisc-net/bin/python export_frame_scores.py
    fisc-net/bin/python export_frame_scores.py --tflite models/fiscnet_qat.tflite
"""

import argparse
import logging
import os

import librosa
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

import config
from inference import load_predictor
from preprocessing import audio_clip_to_melspec_image, extract_centered_context

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

SED_RECORDINGS = os.path.join(config.PROJECT_ROOT, "Models", "BS-SED-UNet", "data", "recordings.csv")


def fiscnet_split():
    """Recording -> train/val/test, reproducing train.py's split."""
    if not os.path.isfile(config.FRAME_MANIFEST):
        raise FileNotFoundError(f"{config.FRAME_MANIFEST} not found; FISC-net's split cannot be reproduced "
                                "without the frame manifest from preprocessing.py")
    frames = pd.read_csv(config.FRAME_MANIFEST)
    frames = frames[frames["label"].isin(config.CLASS_NAMES)]
    recording_labels = frames.groupby("recording")["label"].apply(lambda v: int((v == "bowel_sound").any()))
    recordings = recording_labels.index.to_list()
    train, test = train_test_split(recordings, test_size=config.TEST_SPLIT, stratify=recording_labels.to_list(),
                                   random_state=config.RANDOM_SEED)
    train, val = train_test_split(train, test_size=config.VAL_SPLIT,
                                  stratify=[recording_labels[n] for n in train], random_state=config.RANDOM_SEED)
    split = {n: "train" for n in train}
    split.update({n: "val" for n in val})
    split.update({n: "test" for n in test})
    return split


def frame_images(y, sr):
    """One normalised Mel image per 10 ms frame, as in inference.classify_recording."""
    images = []
    for s_idx in range(0, len(y) - config.FRAME_LENGTH + 1, config.FRAME_HOP_LENGTH):
        context = extract_centered_context(y, s_idx + config.FRAME_LENGTH // 2)
        images.append(np.asarray(audio_clip_to_melspec_image(context, sr), dtype=np.float32) / 255.0)
    return np.stack(images)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keras", default=os.path.join(config.MODEL_DIR, "fiscnet_final.keras"))
    parser.add_argument("--tflite", default=None, help="Score with a .tflite model instead (e.g. the QAT int8 one)")
    parser.add_argument("--recordings", default=SED_RECORDINGS, help="BS-SED-UNet data/recordings.csv")
    parser.add_argument("--out", default=None, help="Output .npz (default: models/frame_scores[_tflite].npz)")
    args = parser.parse_args()
    out = args.out or os.path.join(config.MODEL_DIR, "frame_scores_tflite.npz" if args.tflite else "frame_scores.npz")

    sed = pd.read_csv(args.recordings)
    sed = sed[sed["split"].isin(["val", "test"])]
    fisc_split = fiscnet_split()
    sed["fisc_split"] = sed["recording"].map(fisc_split).fillna("unseen")
    log.info("BS-SED-UNet split vs FISC-net split:\n%s",
             pd.crosstab(sed["split"], sed["fisc_split"], rownames=["BS-SED-UNet"], colnames=["FISC-net"]))
    leaked = sed.loc[sed["fisc_split"] == "train", "recording"].tolist()
    if leaked:
        log.warning("%d BS-SED-UNet val/test recordings were in FISC-net's training set; "
                    "compare_fiscnet.py excludes them", len(leaked))

    predict = load_predictor(None if args.tflite else args.keras, args.tflite)
    batch_predict = predict if not args.tflite else \
        (lambda batch: np.concatenate([predict(image[None]) for image in batch]))

    scores = {}
    for i, row in enumerate(sed.itertuples()):
        y, sr = librosa.load(os.path.join(config.PROJECT_ROOT, row.path), sr=config.SAMPLE_RATE, mono=True)
        pred = np.asarray(batch_predict(frame_images(y, sr)))
        scores[row.recording] = (pred[:, 0] if pred.shape[-1] == 1 else pred[:, 1]).astype(np.float32)
        if (i + 1) % 50 == 0:
            log.info("Scored %d/%d recordings", i + 1, len(sed))

    np.savez_compressed(out, recordings=np.array(list(scores)), leaked=np.array(leaked, dtype=str),
                        **{f"score__{name}": s for name, s in scores.items()})
    log.info("Wrote %d recordings' frame scores to %s", len(scores), out)


if __name__ == "__main__":
    main()
