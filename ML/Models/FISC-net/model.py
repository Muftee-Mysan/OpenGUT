"""
FISC-Netv1 architecture, reconstructed from the published description:

    "With only five convolutional layers, FISC-Netv1 strikes a balance
    between model complexity and efficiency..."

    Table 2 -- FISC-Netv1 architecture details and hyperparameters:
        Convolutional Layers : 16 filters (3x3), stride (1x1)
        Pooling Layer        : Max-pooling (2x2)
        Dropout Layer        : rate 0.5
        Output Layer         : ReLU and Softmax
        Loss                 : Categorical Cross-Entropy
        Optimizer            : Adam

The paper does not publish exact layer-by-layer channel widths beyond
"16 filters" or the placement of every pooling/dropout layer, so this
reconstruction uses the most direct reading: five Conv(16, 3x3, stride
1, ReLU) blocks, each followed by 2x2 max-pooling, then a dropout
layer (0.5) before a dense classification head with softmax output.
Adjust NUM_CONV_LAYERS / FILTERS below if you have access to more
architectural detail (e.g. from Figure 5 in the paper).
"""

import tensorflow as tf
from tensorflow.keras import layers, models

import config

NUM_CONV_LAYERS = 5
FILTERS = 16
KERNEL_SIZE = (3, 3)
STRIDE = (1, 1)
POOL_SIZE = (2, 2)
DROPOUT_RATE = 0.5
DENSE_UNITS = 64  # not specified in the paper; reasonable head size for a 128x128 input


def build_fiscnet(input_shape=(*config.IMG_SIZE, 3), num_classes=config.NUM_CLASSES):
    inputs = layers.Input(shape=input_shape, name="mel_spectrogram")
    # Inputs are normalized to [0, 1] by train.py / inference.py. Keeping
    # preprocessing outside the graph lets TensorFlow Model Optimization use
    # its standard QAT support without a custom Rescaling-layer workaround.
    x = inputs

    for i in range(NUM_CONV_LAYERS):
        x = layers.Conv2D(
            FILTERS, KERNEL_SIZE, strides=STRIDE, padding="same",
            activation="relu", name=f"conv{i + 1}"
        )(x)
        x = layers.MaxPooling2D(POOL_SIZE, name=f"pool{i + 1}")(x)

    x = layers.Flatten(name="flatten")(x)
    x = layers.Dropout(DROPOUT_RATE, name="dropout")(x)
    x = layers.Dense(DENSE_UNITS, activation="relu", name="dense")(x)

    if num_classes == 2:
        # binary bowel / no-bowel: single sigmoid unit is equivalent to a
        # 2-way softmax and trains a bit more stably; see train.py for the
        # matching loss/metric choice. Swap to the commented-out softmax
        # branch if you prefer to keep strictly to the paper's "Softmax"
        # output layer.
        outputs = layers.Dense(1, activation="sigmoid", name="predictions")(x)
        # outputs = layers.Dense(2, activation="softmax", name="predictions")(x)
    else:
        outputs = layers.Dense(num_classes, activation="softmax", name="predictions")(x)

    model = models.Model(inputs, outputs, name="FISC-Netv1")
    return model


if __name__ == "__main__":
    m = build_fiscnet()
    m.summary()
