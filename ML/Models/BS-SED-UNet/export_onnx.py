"""
Exports the inference graph (encoder + decoder + SED head) to ONNX with a
fixed (1, 500, 40) input -- the format STM32Cube.AI imports for MCU
deployment, as in the paper's Fig. 1. Requires `pip install onnx`
(and onnxruntime to check the export with evaluate.py --onnx).

Usage:
    python export_onnx.py
    python evaluate.py --onnx models/bs_sed_unet.onnx
"""

import logging
import os

import torch

import config
from model import load_deploy_model

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def export(weights_path=os.path.join(config.MODEL_DIR, "bs_sed_unet_final.pt"),
           onnx_path=os.path.join(config.MODEL_DIR, "bs_sed_unet.onnx")):
    model = load_deploy_model(weights_path)
    dummy = torch.zeros(1, config.N_FRAMES, config.N_MFCC)
    torch.onnx.export(model, (dummy,), onnx_path, input_names=["mfcc"], output_names=["sed"],
                      opset_version=17, dynamo=False)
    log.info("Wrote %s (%.1f KB)", onnx_path, os.path.getsize(onnx_path) / 1024)
    return onnx_path


if __name__ == "__main__":
    export()
