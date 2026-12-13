"""
Efficient-U-Net (EffUNet) for bowel-sound spotting (paper Fig. 1A), in PyTorch.

Input: (batch, PADDED_FRAMES, 128) standardized log-Mel segment.
Output: (batch, 2, PADDED_FRAMES) logits for {non-BS, BS} per 10 ms frame.

Encoder: EfficientNet-B2 (efficientnet_pytorch, the implementation PSLA's
AudioSet checkpoint was trained with). Decoder: five up-conv blocks (2x2
transposed conv, concatenate the encoder skip, two 3x3 conv/BN/ReLU) back
to the input resolution, a 1x1 conv to two classes and average pooling
over the frequency axis. The softmax is applied by the loss / predict().
"""

import logging
import os

import torch
import torch.nn as nn
from efficientnet_pytorch import EfficientNet

import config

log = logging.getLogger(__name__)


def conv_bn_relu(c_in, c_out):
    return nn.Sequential(nn.Conv2d(c_in, c_out, 3, padding=1, bias=False),
                         nn.BatchNorm2d(c_out), nn.ReLU(inplace=True))


class UpBlock(nn.Module):
    def __init__(self, c_in, c_skip, c_out):
        super().__init__()
        self.up = nn.ConvTranspose2d(c_in, c_out, 2, stride=2)
        self.conv = nn.Sequential(conv_bn_relu(c_out + c_skip, c_out), conv_bn_relu(c_out, c_out))

    def forward(self, x, skip):
        return self.conv(torch.cat([self.up(x), skip], dim=1))


class EffUNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = EfficientNet.from_name(config.ENCODER_NAME, in_channels=1)
        self.encoder._fc = nn.Identity()            # classifier is unused

        # Skips, shallowest first: the input spectrogram, then 1/2 .. 1/16.
        skips = (1,) + tuple(config.ENCODER_SKIP_CHANNELS)
        widths = (config.ENCODER_FEATURE_CHANNELS,) + tuple(config.DECODER_CHANNELS)
        self.decoder = nn.ModuleList(UpBlock(c_in, c_skip, c_out)
                                     for c_in, c_out, c_skip in zip(widths, widths[1:], reversed(skips)))
        self.head = nn.Conv2d(widths[-1], 2, 1)
        for module in [*self.decoder.modules(), self.head]:     # He initialisation (paper)
            if isinstance(module, (nn.Conv2d, nn.ConvTranspose2d)):
                nn.init.kaiming_normal_(module.weight, nonlinearity="relu")
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def forward(self, logmel):
        x = logmel.unsqueeze(1).transpose(2, 3)                 # (B, 1, mel, time), as in PSLA
        endpoints = self.encoder.extract_endpoints(x)
        skips = [x] + [endpoints[f"reduction_{i}"] for i in range(1, 5)]
        x = endpoints["reduction_6"]                            # 1/32, after the head conv
        for block, skip in zip(self.decoder, reversed(skips)):
            x = block(x, skip)
        return self.head(x).mean(dim=2)                         # average over frequency

    @torch.no_grad()
    def predict(self, logmel):
        """Per-frame bowel-sound probability (batch, PADDED_FRAMES)."""
        return torch.softmax(self(logmel).float(), dim=1)[:, 1]


def init_encoder(model, source):
    """Initialise the encoder: "audioset" (PSLA checkpoint at
    config.AUDIOSET_WEIGHTS, paper), "imagenet" or "none"."""
    if source == "none":
        return
    if source == "imagenet":
        pretrained = EfficientNet.from_pretrained(config.ENCODER_NAME, in_channels=1)
        pretrained._fc = nn.Identity()
        model.encoder.load_state_dict(pretrained.state_dict())
        log.info("Encoder initialised from ImageNet weights (the 1-channel stem stays random)")
        return
    if not os.path.isfile(config.AUDIOSET_WEIGHTS):
        raise FileNotFoundError(f"{config.AUDIOSET_WEIGHTS} not found. Download PSLA's AudioSet EfficientNet-B2 "
                                "checkpoint (see README.md) or pass --encoder-init imagenet / none.")
    state = torch.load(config.AUDIOSET_WEIGHTS, map_location="cpu", weights_only=True)
    state = state.get("state_dict", state)
    # PSLA keys look like "module.effnet._conv_stem.weight"; its attention head is dropped.
    encoder_state = {key.split("effnet.", 1)[1]: value for key, value in state.items() if "effnet." in key}
    if not encoder_state:
        raise ValueError(f"No 'effnet.' weights in {config.AUDIOSET_WEIGHTS}: {list(state)[:5]} ...")
    missing, unexpected = model.encoder.load_state_dict(encoder_state, strict=False)
    log.info("Encoder initialised from AudioSet: %d tensors loaded, %d missing, %d unexpected",
             len(encoder_state) - len(unexpected), len(missing), len(unexpected))
    if missing:
        log.warning("Encoder tensors not in the checkpoint (left random): %s", missing[:10])


def load_model(path=config.WEIGHTS_FILE, device="cpu"):
    """Return (model in eval mode, mean, std) from a train.py checkpoint."""
    checkpoint = torch.load(path, map_location=device, weights_only=True)
    model = EffUNet()
    model.load_state_dict(checkpoint["model"])
    return model.to(device).eval(), checkpoint["mean"], checkpoint["std"]


if __name__ == "__main__":
    net = EffUNet().eval()
    print("parameters: %.2f M" % (sum(p.numel() for p in net.parameters()) / 1e6))
    print("output:", tuple(net(torch.zeros(1, config.PADDED_FRAMES, config.N_MELS)).shape))
