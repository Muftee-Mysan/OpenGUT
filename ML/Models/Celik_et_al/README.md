# Celik et al. (bowel-sound event detection, CWT features)

This folder builds on the code published with:

> Yusuf Celik (Munzur University). *Code for: Deep Learning-Based Detection of
> Bowel Sound Events in Continuous Recordings.* Zenodo, 2026.
> https://doi.org/10.5281/zenodo.19202274 — licensed under
> [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (copyright notice: MIT License).

Please keep this credit when you copy or change these files.

| File | What it does |
|---|---|
| `preprocess.py` | Continuous wavelet transform (LF 80–400 Hz, HF 500–1700 Hz), 10 ms RMS pooling, writes the HDF5 feature file |
| `train.py` | Training and evaluation on the HDF5 features: cross-validation, calibration, temporal post-processing, file-level results |
| `analyse.py` | Plots a trained run's predictions on chosen recordings |
| `model.ipynb` | The same steps as a notebook |

## Data

The scripts use the Ficek et al. bowel-sound dataset from Kaggle (it is not stored
in this repository). Set where it is and where outputs go:

    BS_DATA_DIR=/path/to/bowel-sounds/data   # default: ../../datasets/bowel-sounds/data (ML/datasets/)
    CELIK_OUT_DIR=/path/to/outputs           # default: this folder (outputs are git-ignored)
