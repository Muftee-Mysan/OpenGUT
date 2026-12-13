"""
Trains BS-SED-UNet in the paper's stages (Sec. II-C2/3), all on the
labeled Kaggle recordings:

    A1  supervised frame-level SED (weighted BCE)
    A2  SED + masked-MFCC reconstruction with the encoder frozen;
        alpha ramps from ALPHA_START to ALPHA_END (paper eq. 12)
    B   fine-tuning with frame + clip-level SED loss (linear-softmax
        pooling, eq. 13); reconstruction head dropped; smaller encoder LR

Augmentation: time shift, FilterAugment on log-Mel bands, Mixup and
Gaussian noise. The best epoch of each stage (by validation frame F1)
is carried into the next one.

Usage:
    python preprocessing.py      # once, builds data/clips.npz
    python train.py
    python train.py --stages B   # resume from models/bs_sed_unet_full.pt
"""

import argparse
import copy
import json
import logging
import os

import numpy as np
import pandas as pd
import torch

import config
import features
from evaluate import evaluate_split, tune_thresholds
from model import BSSEDUNet, DeployModel, linear_softmax_pool

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

torch.manual_seed(config.RANDOM_SEED)
np.random.seed(config.RANDOM_SEED)
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")

FULL_WEIGHTS = os.path.join(config.MODEL_DIR, "bs_sed_unet_full.pt")
FINAL_WEIGHTS = os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt")


# ---------------------------------------------------------------------
# Data (whole clip set fits in memory: ~80 KB per clip)
# ---------------------------------------------------------------------
def load_clips():
    for path in (config.FEATURES_FILE, config.RECORDINGS_FILE, config.NORM_STATS_FILE):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{path} not found. Run preprocessing.py first.")
    split_of_rec = pd.read_csv(config.RECORDINGS_FILE)["split"].to_numpy()
    with np.load(config.FEATURES_FILE) as data:
        clip_split = split_of_rec[data["recording"]]
        return {part: tuple(torch.from_numpy(data[key][clip_split == part].astype(np.float32))
                            for key in ("logmel", "labels", "weights"))
                for part in ("train", "val")}


def batches(split_data, shuffle):
    n = len(split_data[0])
    order = torch.randperm(n) if shuffle else torch.arange(n)
    for i in range(0, n, config.BATCH_SIZE):
        index = order[i:i + config.BATCH_SIZE]
        yield tuple(t[index].to(DEVICE, non_blocking=True) for t in split_data)


class MFCC:
    """log-Mel -> orthonormal DCT-II -> z-score, matching features.py."""

    def __init__(self, stats):
        k = torch.arange(config.N_MELS, dtype=torch.float64)
        basis = torch.cos(torch.pi / config.N_MELS * (k[None, :] + 0.5) * k[:, None])
        basis[0] *= 1 / np.sqrt(2)
        self.dct = (basis * np.sqrt(2 / config.N_MELS))[:config.N_MFCC].T.float().to(DEVICE)
        self.mean = torch.from_numpy(stats["mean"]).to(DEVICE)
        self.std = torch.from_numpy(stats["std"]).to(DEVICE)

    def __call__(self, logmel):
        return (logmel @ self.dct - self.mean) / self.std


def time_shift(x, y, w):
    shift = torch.randint(-config.MAX_TIME_SHIFT_FRAMES, config.MAX_TIME_SHIFT_FRAMES + 1,
                          (len(x), 1), device=DEVICE)
    index = (torch.arange(config.N_FRAMES, device=DEVICE)[None] - shift) % config.N_FRAMES
    return (torch.gather(x, 1, index[..., None].expand_as(x)), torch.gather(y, 1, index),
            torch.gather(w, 1, index))


def filter_augment(logmel):
    """Random step-wise gain per group of Mel bands (FilterAugment, step type)."""
    batch = len(logmel)
    low, high = config.FILTER_AUG_BANDS
    n_bands = torch.randint(low, high + 1, (batch, 1), device=DEVICE)
    boundaries = torch.randint(1, config.N_MELS, (batch, high - 1), device=DEVICE).sort(-1).values
    used = torch.arange(high - 1, device=DEVICE)[None] < n_bands - 1
    boundaries = torch.where(used, boundaries, config.N_MELS + 1)
    band_of_bin = (torch.arange(config.N_MELS, device=DEVICE)[None, :, None] >= boundaries[:, None]).sum(-1)
    gains_db = torch.empty(batch, high, device=DEVICE).uniform_(*config.FILTER_AUG_DB_RANGE)
    gain = torch.gather(gains_db, 1, band_of_bin) / 10.0          # dB -> log10 power
    apply = (torch.rand(batch, 1, 1, device=DEVICE) < config.FILTER_AUG_PROB).float()
    return logmel + apply * gain[:, None, :]


def mixup(x, y, w):
    beta = torch.distributions.Beta(config.MIXUP_ALPHA, config.MIXUP_ALPHA)
    lam = beta.sample((len(x),)).to(DEVICE)
    lam = torch.where(torch.rand(len(x), device=DEVICE) < config.MIXUP_PROB, lam, torch.ones_like(lam))
    perm = torch.randperm(len(x), device=DEVICE)
    lx, ly = lam[:, None, None], lam[:, None]
    return lx * x + (1 - lx) * x[perm], ly * y + (1 - ly) * y[perm], w * w[perm]


def prepare(batch, mfcc, training):
    x, y, w = batch
    if training:
        x, y, w = time_shift(x, y, w)
        x = filter_augment(x)
    x = mfcc(x)
    if training:
        x, y, w = mixup(x, y, w)
        x = x + config.GAUSSIAN_NOISE_STD * torch.randn_like(x)
    return x, y, w


# ---------------------------------------------------------------------
# Losses and validation
# ---------------------------------------------------------------------
def weighted_bce(y, p, w, pos_weight):
    p = p.clamp(1e-7, 1 - 1e-7)
    loss = -(pos_weight * y * torch.log(p) + (1 - y) * torch.log(1 - p))
    return (loss * w).sum() / (w.sum() + 1e-7)


def clip_bce(y, p, w):
    """Clip-level loss; a clip is positive if any of its frames is."""
    clip_true = (y * w).amax(-1)
    clip_pred = linear_softmax_pool(p, w)
    return weighted_bce(clip_true, clip_pred, torch.ones_like(clip_true), 1.0)


@torch.no_grad()
def validation_f1(model, val_data, mfcc):
    model.eval()
    tp = fp = fn = 0.0
    for batch in batches(val_data, shuffle=False):
        x, y, w = prepare(batch, mfcc, training=False)
        pred = (model(x)[0] >= config.FRAME_POSITIVE_THRESHOLD).float()
        tp += float((pred * y * w).sum())
        fp += float((pred * (1 - y) * w).sum())
        fn += float(((1 - pred) * y * w).sum())
    return 2 * tp / (2 * tp + fp + fn) if tp else 0.0


def run_stage(name, model, epochs, data, mfcc, step_fn, history, frozen=()):
    """Train with early stopping on validation frame F1. The incoming weights are
    the baseline, so a stage that never improves on them leaves them unchanged."""
    best_f1, best_state, patience = validation_f1(model, data["val"], mfcc), copy.deepcopy(model.state_dict()), 0
    log.info("[%s] starting val_frame_f1=%.4f", name, best_f1)
    for epoch in range(epochs):
        model.train()
        for module in frozen:        # frozen parts also keep their BatchNorm statistics
            module.eval()
        losses = [step_fn(prepare(batch, mfcc, training=True), epoch)
                  for batch in batches(data["train"], shuffle=True)]
        f1 = validation_f1(model, data["val"], mfcc)
        history.append({"stage": name, "epoch": epoch + 1, "loss": float(np.mean(losses)), "val_f1": f1})
        log.info("[%s] epoch %d/%d loss=%.4f val_frame_f1=%.4f", name, epoch + 1, epochs, np.mean(losses), f1)
        if f1 > best_f1:
            best_f1, best_state, patience = f1, copy.deepcopy(model.state_dict()), 0
        else:
            patience += 1
            if patience >= config.EARLY_STOP_PATIENCE:
                log.info("[%s] early stop; best val_frame_f1=%.4f", name, best_f1)
                break
    model.load_state_dict(best_state)
    torch.save(model.state_dict(), FULL_WEIGHTS)
    log.info("[%s] kept weights with val_frame_f1=%.4f", name, best_f1)


def _params(*modules):
    return [p for m in modules for p in (m.parameters() if isinstance(m, torch.nn.Module) else [m])]


# ---------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------
def stage_a1(model, data, mfcc, pos_weight, history):
    optimizer = torch.optim.Adam(_params(model.encoder, model.decoder, model.sed_head), lr=config.SED_LR)

    def step(batch, epoch):
        x, y, w = batch
        loss = weighted_bce(y, model(x)[0], w, pos_weight)
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        return loss.item()

    run_stage("A1-sed", model, config.SED_EPOCHS, data, mfcc, step, history)


def stage_a2(model, data, mfcc, pos_weight, history):
    model.encoder.requires_grad_(False)
    optimizer = torch.optim.Adam(_params(model.decoder, model.sed_head, model.recon_head, model.mask_token),
                                 lr=config.RECON_LR)
    ramp = max(1, config.RECON_EPOCHS - 1)

    def step(batch, epoch):
        x, y, w = batch
        alpha = config.ALPHA_START + (config.ALPHA_END - config.ALPHA_START) * min(epoch / ramp, 1.0)
        masked = (torch.rand_like(w) < config.MASK_RATIO).float() * w
        use_token = masked * (torch.rand_like(w) < config.MASK_TOKEN_FRACTION).float()
        noisy = torch.where((masked - use_token).bool()[..., None], torch.randn_like(x), x)
        sed, recon = model(noisy, token_flags=use_token)
        sed_loss = weighted_bce(y, sed, w, pos_weight)
        recon_err = (recon - x).pow(2).mean(-1)
        recon_loss = (recon_err * masked).sum() / (masked.sum() + 1e-7)
        loss = alpha * sed_loss + (1 - alpha) * recon_loss
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        return loss.item()

    run_stage("A2-masked", model, config.RECON_EPOCHS, data, mfcc, step, history, frozen=(model.encoder,))
    model.encoder.requires_grad_(True)


def stage_b(model, data, mfcc, pos_weight, history):
    optimizer = torch.optim.Adam([
        {"params": _params(model.encoder), "lr": config.FINETUNE_ENCODER_LR},
        {"params": _params(model.decoder, model.sed_head), "lr": config.FINETUNE_LR},
    ])

    def step(batch, epoch):
        x, y, w = batch
        sed = model(x)[0]
        loss = weighted_bce(y, sed, w, pos_weight) + config.CLIP_LOSS_WEIGHT * clip_bce(y, sed, w)
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        return loss.item()

    run_stage("B-finetune", model, config.FINETUNE_EPOCHS, data, mfcc, step, history)


STAGES = {"A1": stage_a1, "A2": stage_a2, "B": stage_b}


def train(stages=("A1", "A2", "B")):
    os.makedirs(config.MODEL_DIR, exist_ok=True)
    stats = features.load_norm_stats()
    mfcc = MFCC(stats)
    data = load_clips()

    _, train_labels, train_weights = data["train"]
    positives = float((train_labels * train_weights).sum())
    pos_weight = (float(train_weights.sum()) - positives) / positives if config.USE_POS_WEIGHT and positives else 1.0
    log.info("Device=%s train clips=%d val clips=%d pos_weight=%.2f", DEVICE, len(train_labels),
             len(data["val"][0]), pos_weight)

    model = BSSEDUNet().to(DEVICE)
    log.info("Inference-model parameters: %d", sum(p.numel() for p in DeployModel(model).parameters()))
    if stages[0] != "A1":
        model.load_state_dict(torch.load(FULL_WEIGHTS, map_location=DEVICE, weights_only=True))
        log.info("Resumed from %s", FULL_WEIGHTS)

    history = []
    for name in stages:
        STAGES[name](model, data, mfcc, pos_weight, history)

    torch.save(model.state_dict(), FINAL_WEIGHTS)
    log.info("Saved final weights to %s", FINAL_WEIGHTS)
    with open(os.path.join(config.MODEL_DIR, "history.json"), "w") as f:
        json.dump(history, f, indent=2)

    deploy = DeployModel(model).eval()

    @torch.no_grad()
    def predict(batch):
        return deploy(torch.from_numpy(batch.astype(np.float32)).to(DEVICE)).cpu().numpy()

    thresholds = tune_thresholds(predict, stats)
    with open(config.THRESHOLDS_FILE, "w") as f:
        json.dump(thresholds, f, indent=2)
    metrics = evaluate_split(predict, "test", stats, thresholds)
    with open(os.path.join(config.MODEL_DIR, "test_metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stages", nargs="+", default=["A1", "A2", "B"], choices=list(STAGES))
    train(tuple(parser.parse_args().stages))
