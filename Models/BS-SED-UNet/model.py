"""
Lightweight U-Net of BS-Blocks for frame-level bowel-sound detection
(paper Sec. II-C1 and Fig. 2), in PyTorch.

Input: (batch, 500, 40) z-scored MFCCs of a 5 s clip. forward() returns
    sed   (batch, 500)      per-frame bowel-sound probability
    recon (batch, 500, 40)  masked-MFCC reconstruction (pretraining only)

Submodules are grouped as encoder / decoder / sed_head / recon_head so
train.py can freeze or give them separate learning rates.
"""

import torch
import torch.nn as nn
import torch.nn.functional as F

import config

# 3 maxpools halve the time axis 3 times; pad 500 -> 504 so it divides by 8.
_TIME_PAD = (-config.N_FRAMES) % 8


def conv_bn_relu(c_in, c_out, kernel):
    return nn.Sequential(nn.Conv2d(c_in, c_out, kernel, padding=kernel // 2, bias=False),
                         nn.BatchNorm2d(c_out), nn.ReLU(inplace=True))


class BSBlock(nn.Module):
    """1x1 depth compression -> 3x3 conv -> 1x1 depth expansion, + residual (eq. 7)."""

    def __init__(self, channels):
        super().__init__()
        squeeze = max(8, channels // config.BLOCK_SQUEEZE_RATIO)
        self.body = nn.Sequential(conv_bn_relu(channels, squeeze, 1), conv_bn_relu(squeeze, squeeze, 3),
                                  nn.Conv2d(squeeze, channels, 1, bias=False), nn.BatchNorm2d(channels))

    def forward(self, x):
        return F.relu(x + self.body(x))


class EncoderStage(nn.Module):
    """maxpool -> BS-Block -> conv/BN/ReLU to the new depth (eq. 8)."""

    def __init__(self, c_in, c_out):
        super().__init__()
        self.block = BSBlock(c_in)
        self.conv = conv_bn_relu(c_in, c_out, 3)

    def forward(self, x):
        return self.conv(self.block(F.max_pool2d(x, 2)))


class DecoderStage(nn.Module):
    """upsample -> BS-Block -> concat encoder skip -> conv/BN/ReLU (eq. 9)."""

    def __init__(self, c_in, c_skip):
        super().__init__()
        self.up = nn.ConvTranspose2d(c_in, c_skip, 2, stride=2)
        self.block = BSBlock(c_skip)
        self.conv = conv_bn_relu(2 * c_skip, c_skip, 3)

    def forward(self, x, skip):
        return self.conv(torch.cat([self.block(self.up(x)), skip], dim=1))


class Encoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.stem = conv_bn_relu(1, config.STEM_CHANNELS, 3)
        depths = (config.STEM_CHANNELS,) + tuple(config.STAGE_CHANNELS)
        self.stages = nn.ModuleList(EncoderStage(a, b) for a, b in zip(depths, depths[1:]))

    def forward(self, mfcc):
        x = F.pad(mfcc.unsqueeze(1), (0, 0, 0, _TIME_PAD))
        skips = [self.stem(x)]
        for stage in self.stages:
            skips.append(stage(skips[-1]))
        return skips


class Decoder(nn.Module):
    def __init__(self):
        super().__init__()
        depths = (config.STEM_CHANNELS,) + tuple(config.STAGE_CHANNELS)
        self.stages = nn.ModuleList(DecoderStage(depths[i + 1], depths[i]) for i in reversed(range(len(depths) - 1)))

    def forward(self, skips):
        x = skips[-1]
        for stage, skip in zip(self.stages, reversed(skips[:-1])):
            x = stage(x, skip)
        return x[:, :, :config.N_FRAMES]


class SEDHead(nn.Module):
    """1x1 conv, then a frame-wise FC stack shared across all 500 frames."""

    def __init__(self):
        super().__init__()
        self.conv = nn.Conv2d(config.STEM_CHANNELS, config.HEAD_CHANNELS, 1)
        self.fc = nn.Sequential(nn.Linear(config.HEAD_CHANNELS * config.N_MFCC, config.HEAD_HIDDEN),
                                nn.ReLU(inplace=True), nn.Dropout(config.HEAD_DROPOUT),
                                nn.Linear(config.HEAD_HIDDEN, 1))

    def forward(self, x):
        x = F.relu(self.conv(x))                        # (B, C, T, F)
        x = x.permute(0, 2, 1, 3).flatten(2)            # (B, T, C*F)
        return torch.sigmoid(self.fc(x).squeeze(-1))    # (B, T)


class BSSEDUNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = Encoder()
        self.decoder = Decoder()
        self.sed_head = SEDHead()
        self.recon_head = nn.Conv2d(config.STEM_CHANNELS, 1, 1)
        self.mask_token = nn.Parameter(torch.zeros(config.N_MFCC))

    def forward(self, mfcc, token_flags=None):
        if token_flags is not None:
            mfcc = torch.where(token_flags.bool().unsqueeze(-1), self.mask_token, mfcc)
        features = self.decoder(self.encoder(mfcc))
        return self.sed_head(features), self.recon_head(features).squeeze(1)


class DeployModel(nn.Module):
    """The inference graph: encoder + decoder + SED head only."""

    def __init__(self, model):
        super().__init__()
        self.encoder, self.decoder, self.sed_head = model.encoder, model.decoder, model.sed_head

    def forward(self, mfcc):
        return self.sed_head(self.decoder(self.encoder(mfcc)))


def linear_softmax_pool(frame_probs, frame_weights=None):
    """Clip-level probability sum(p^2)/sum(p) (paper eq. 13)."""
    p = frame_probs.clamp(1e-5, 1.0)
    if frame_weights is not None:
        p = p * frame_weights
    clip = (p * p).sum(-1) / (p.sum(-1) + 1e-7)
    return clip.clamp(1e-7, 1.0)


def load_deploy_model(path, device="cpu"):
    model = BSSEDUNet()
    model.load_state_dict(torch.load(path, map_location=device, weights_only=True))
    return DeployModel(model).to(device).eval()


if __name__ == "__main__":
    net = DeployModel(BSSEDUNet())
    print(net)
    print("parameters:", sum(p.numel() for p in net.parameters()))
