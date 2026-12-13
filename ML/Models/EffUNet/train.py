"""
Trains EffUNet as in the paper ("Training and Data Augmentation"):

    25 epochs, batch 32 drawn without class balancing, Adam (lr 1e-4,
    betas 0.95 / 0.999, weight decay 5e-7), lr x0.85 per epoch from the
    6th epoch, loss = cross-entropy + dice over the frame mask.
    Augmentation per batch: frequency / time masking, +-10 frame time
    shift, white noise.

As in the paper there is no early stopping: the weights after the last
epoch are kept. The validation frame F1 is logged for monitoring only.

Usage:
    python preprocessing.py      # once per dataset
    python train.py
    python train.py --encoder-init imagenet --batch-size 16
"""

import argparse
import json
import logging
import os
import random

import numpy as np
import torch
import torch.nn.functional as F

import config
import dataset
from evaluate import evaluate_split, predict_segments
from model import EffUNet, init_encoder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

torch.manual_seed(config.RANDOM_SEED)
np.random.seed(config.RANDOM_SEED)
random.seed(config.RANDOM_SEED)
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def augment(x, y):
    """x (B, T, mel) standardized, so 0 is the mean; y (B, T)."""
    width = random.randint(0, config.MAX_FREQ_MASK_BINS)
    first = random.randint(0, config.N_MELS - width)
    x[:, :, first:first + width] = 0
    width = random.randint(0, int(config.MAX_TIME_MASK_FRACTION * config.N_FRAMES))
    first = random.randint(0, config.N_FRAMES - width)
    x[:, first:first + width] = 0
    x = x + torch.rand_like(x) * random.uniform(0, config.MAX_NOISE_MAGNITUDE)
    shift = random.randint(-config.MAX_TIME_SHIFT_FRAMES, config.MAX_TIME_SHIFT_FRAMES)
    return torch.roll(x, shift, dims=1), torch.roll(y, shift, dims=1)


def spotting_loss(logits, y):
    """Cross-entropy + dice loss (paper eq. 5; the dice term is 1 - dice so
    that both are minimised). The dice is taken over the whole batch: most
    segments hold no bowel sound, where a per-segment dice is undefined."""
    logits = logits.float()
    p = torch.softmax(logits, dim=1)[:, 1]
    target = y.float()
    dice = (2 * (p * target).sum() + config.DICE_EPS) / ((p * p).sum() + (target * target).sum() + config.DICE_EPS)
    return F.cross_entropy(logits, y) + 1 - dice


def validation_f1(model, x, y):
    pred = predict_segments(model, x, DEVICE)[:, :config.N_FRAMES] >= config.BS_THRESHOLD
    truth = y[:, :config.N_FRAMES].astype(bool)
    tp = np.sum(pred & truth)
    return float(2 * tp / (2 * tp + np.sum(pred & ~truth) + np.sum(~pred & truth))) if tp else 0.0


def train(encoder_init="audioset", epochs=config.EPOCHS, batch_size=config.BATCH_SIZE):
    os.makedirs(config.MODEL_DIR, exist_ok=True)
    cache = dataset.load_cache()
    train_x, train_y, _, _ = dataset.split_segments(cache, "train", hop=config.TRAIN_SEGMENT_HOP_FRAMES)
    val_x, val_y, _, _ = dataset.split_segments(cache, "val")
    train_x, train_y = torch.from_numpy(train_x), torch.from_numpy(train_y)
    log.info("Device=%s dataset=%s train segments=%d val segments=%d bs_frames=%.2f%%", DEVICE, config.DATASET,
             len(train_x), len(val_x), 100.0 * float(train_y[:, :config.N_FRAMES].float().mean()))

    model = EffUNet()
    init_encoder(model, encoder_init)
    model.to(DEVICE)
    log.info("Parameters: %.2f M", sum(p.numel() for p in model.parameters()) / 1e6)

    optimizer = torch.optim.Adam(model.parameters(), lr=config.LEARNING_RATE, betas=config.ADAM_BETAS,
                                 weight_decay=config.WEIGHT_DECAY)
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda epoch: config.LR_DECAY ** max(0, epoch + 2 - config.LR_DECAY_START_EPOCH))
    use_amp = config.USE_AMP and DEVICE.type == "cuda"
    scaler = torch.amp.GradScaler(DEVICE.type, enabled=use_amp)

    history = []
    for epoch in range(epochs):
        model.train()
        losses = []
        order = torch.randperm(len(train_x))
        for i in range(0, len(order), batch_size):
            index = order[i:i + batch_size]
            x, y = augment(train_x[index].to(DEVICE), train_y[index].to(DEVICE))
            with torch.autocast(DEVICE.type, enabled=use_amp):
                logits = model(x)
            loss = spotting_loss(logits, y)
            optimizer.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            losses.append(loss.item())
        f1 = validation_f1(model, val_x, val_y)
        history.append({"epoch": epoch + 1, "loss": float(np.mean(losses)), "val_frame_f1": f1,
                        "lr": scheduler.get_last_lr()[0]})
        log.info("epoch %d/%d loss=%.4f val_frame_f1=%.4f lr=%.2e", epoch + 1, epochs, np.mean(losses), f1,
                 scheduler.get_last_lr()[0])
        scheduler.step()

    torch.save({"model": model.state_dict(), "mean": cache["mean"], "std": cache["std"]}, config.WEIGHTS_FILE)
    log.info("Saved %s", config.WEIGHTS_FILE)
    with open(os.path.join(config.MODEL_DIR, "history.json"), "w") as f:
        json.dump(history, f, indent=2)
    metrics = evaluate_split(model, cache, "test", DEVICE)
    with open(os.path.join(config.MODEL_DIR, "test_metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--encoder-init", default="audioset", choices=["audioset", "imagenet", "none"])
    parser.add_argument("--epochs", type=int, default=config.EPOCHS)
    parser.add_argument("--batch-size", type=int, default=config.BATCH_SIZE)
    args = parser.parse_args()
    train(args.encoder_init, args.epochs, args.batch_size)
