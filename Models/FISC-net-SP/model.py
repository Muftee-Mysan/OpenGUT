"""
Single-pass FISC-Net: FISC-Netv1's five Conv(16, 3x3, ReLU) layers with
three changes, so a whole clip is scored in one forward pass:

    pooling  2x2 -> 1x2: only the Mel axis shrinks, time keeps one step
             per 10 ms frame
    head     Flatten -> Dense -> 1 output becomes the same Dense stack
             applied at every frame (1x1 convolutions)
    input    128x128 RGB spectrogram image -> (N_FRAMES, N_MELS, 1) log-Mel

Input:  (batch, 200, 40, 1) z-scored log-Mel of a 2 s clip
Output: (batch, 200, 1)     bowel-sound probability of every 10 ms frame

Inputs are standardized outside the graph (scoring.standardize), as in
Models/FISC-net, so standard QAT applies without custom layers.
"""

from tensorflow.keras import layers, models

import settings


def build_fiscnet_sp(n_frames=settings.N_FRAMES, n_mels=settings.N_MELS):
    inputs = layers.Input(shape=(n_frames, n_mels, 1), name="log_mel")
    x = inputs

    for i, dilation in enumerate(settings.TIME_DILATIONS):
        x = layers.Conv2D(
            settings.FILTERS, settings.KERNEL_SIZE, padding="same",
            dilation_rate=(dilation, 1), activation="relu", name=f"conv{i + 1}"
        )(x)
        if x.shape[2] > 1:
            x = layers.MaxPooling2D((1, 2), name=f"pool{i + 1}")(x)

    # 40 Mel rows are pooled down to 1; other N_MELS may leave a few rows.
    if x.shape[2] > 1:
        x = layers.Reshape((n_frames, 1, x.shape[2] * x.shape[3]), name="frame_features")(x)

    x = layers.Dropout(settings.DROPOUT_RATE, name="dropout")(x)
    x = layers.Conv2D(settings.HEAD_UNITS, 1, activation="relu", name="dense")(x)
    x = layers.Conv2D(1, 1, activation="sigmoid", name="predictions")(x)
    outputs = layers.Reshape((n_frames, 1), name="frame_probabilities")(x)

    return models.Model(inputs, outputs, name="FISC-Net-SP")


if __name__ == "__main__":
    build_fiscnet_sp().summary()
