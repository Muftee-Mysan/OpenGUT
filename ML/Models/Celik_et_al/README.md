# Celik et al. (bowel-sound event detection, CWT features)

Code in this folder is adapted from:

> Y. Celik (Munzur University), *Code for: Deep Learning-Based Detection of Bowel Sound
> Events in Continuous Recordings*, Zenodo, https://doi.org/10.5281/zenodo.19202274
> (the notebook `BowelResults.ipynb`).

**Changes:** file paths; the CWT frequency bands in `preprocess.py`; figure saving in
`analyse.py`.

**Licence:** the Zenodo record lists two: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
(Rights) and the MIT License (Copyright). Both require this credit, so keep it when you
copy or change these files.

| File | What it does |
|---|---|
| `preprocess.py` | Continuous wavelet transform (LF 80–450 Hz, HF 450–1700 Hz; the original used 80–400 / 500–1700 Hz), 10 ms RMS pooling; writes the HDF5 feature file |
| `train.py` | Training and evaluation on the HDF5 features: cross-validation, calibration, temporal post-processing, file-level results |
| `analyse.py` | Plots a trained run's predictions on chosen recordings and saves them as PNG |
| `model.ipynb` | The original steps as a notebook (original CWT bands) |

## Data

The scripts use the Ficek et al. bowel-sound dataset from Kaggle (it is not stored in
this repository). By default they read it from `ML/datasets/bowel-sounds/data`, the same
place as FISC-net and EffUNet, and write their outputs into this folder (git-ignored).
To use other folders:

    BS_DATA_DIR=/path/to/bowel-sounds/data
    CELIK_OUT_DIR=/path/to/outputs

Run the notebook from this folder: it finds `ML/` from its working directory.
