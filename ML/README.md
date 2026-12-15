# ML — bowel-sound models and tools

Research code for finding and classifying bowel sounds (BS) in OpenGUT recordings.
Nothing here is needed to build the firmware or the app. The on-board analysis in
`Firmware/` (opcode 0x25, the app's **Analyse** button) is a C port (Lithira Budvin) of
`Models/BS-Signal-Classifier/classify_bs.py`.

Datasets, trained models and outputs are not committed (see `.gitignore`).
Each folder says where its data goes.

| Folder | What it is |
|---|---|
| [`Models/BS-Signal-Classifier`](Models/BS-Signal-Classifier) | Signal-based BS detector and type classifier (SB, MB, CRS, HS, CS, UNC) with ambient-noise rejection. No neural network. |
| [`Models/FISC-net`](Models/FISC-net) | Re-implementation of FISC-Net (Mutlu & Serbes): BS vs no BS per clip |
| [`Models/FISC-net-SP`](Models/FISC-net-SP) | Single-pass FISC-Net: one BS probability per 10 ms frame |
| [`Models/FISC-net-SP-synth`](Models/FISC-net-SP-synth) | FISC-net-SP trained on synthetic clips, Edge Impulse export |
| [`Models/FISC-net-SP-device`](Models/FISC-net-SP-device) | Device-style features, the int8 model for the nRF52840, C feature code and benchmarks; also the optional "model gate" for the classifier |
| [`Models/BS-SED-UNet`](Models/BS-SED-UNet) | Re-implementation of the sound-event-detection part of Zhang et al. (IEEE IoT J. 2025) |
| [`Models/EffUNet`](Models/EffUNet) | Re-implementation of Baronetto et al. (JMIR AI 2024) frame-level event spotting |
| [`Models/Celik_et_al`](Models/Celik_et_al) | CWT features + deep learning, adapted from Y. Celik's published code (Zenodo, CC BY 4.0 / MIT; credited in its README) |
| [`Bowel_Sound_Generation/Model_1`](Bowel_Sound_Generation/Model_1) | Synthetic bowel-sound generator after Du et al. (JASA 2018) |
| [`annotator`](annotator) | Local web page to mark the classifier's events right or wrong by eye and ear; labels in `annotator/annotations/<name>/` |
| [`annotator_denoised`](annotator_denoised) | The same for already-denoised (ANC) recordings, with the raw body microphone shown beside it |

The annotators listen on `127.0.0.1` only. Start them as described at the top of
their `server.py`.
