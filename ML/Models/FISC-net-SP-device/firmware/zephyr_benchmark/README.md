# Whole-system speed test on the nRF5340

This test measures how long the bowel-sound detector takes on the real
board: the audio feature extraction plus the neural network. It answers
one question: can the board keep up with live audio?

You build one small program, flash it, and read three numbers from the
serial port. No microphone is needed; the program generates its own test
signal.

**Status:** the program has not been built or run on a board yet. The
feature code is tested on a PC and the model is tested in Edge Impulse,
but this is the first time the two are joined on hardware. If something
fails, see [If something goes wrong](#if-something-goes-wrong).

## What you need

| Item | Notes |
|---|---|
| nRF5340 DK | Other Nordic boards work with a different board name in step 5 |
| nRF Connect SDK | Installed and able to build and flash a sample |
| Edge Impulse account | Free; only needed if you do step 1 yourself |
| The model file | `ei_fiscnet_sp_int8_full.tflite`. It is not in git; ask for it, or for access to the Edge Impulse project |
| The feature code and its constants | `bs_features.c`, `bs_features.h`, `bs_feature_tables.h` in this folder |
| The benchmark | `main.cpp` in this folder |

Everything for this test except the model is in this folder. The model
file and `bs_feature_tables.h` belong together: the header holds
constants taken from that exact model. Do not mix them with the nRF52840
setup in [`../nrf52840_benchmark`](../nrf52840_benchmark/README.md),
which uses a different model and header.

## Steps

### 1. Put the model into Edge Impulse

Skip this step if you were given access to a project that already has
the model.

1. Create a new project in Edge Impulse Studio.
2. On the Dashboard, choose **Upload your model**.
3. Upload `ei_fiscnet_sp_int8_full.tflite`.
4. Set **Model input** to **Other** and **Model output** to **Freeform**.
5. Click **Save model** and wait for its job to finish. The dot next to
   **Upload model** in the sidebar turns green; until it does, the
   Deployment page reports that the impulse is not fully trained.

The page should show no "unquantized" warning. With the engine set to
**TensorFlow Lite**, its estimate for the nRF5340 DK is 377 ms, 232 KB
of RAM and 57 KB of flash for the model alone.

### 2. Download the model as a C++ library

1. Open **Deployment** in the project.
2. Choose **C++ library**.
3. Keep the quantized (int8) model. As the engine, select
   **TensorFlow Lite**: the EON Compiler is not offered for uploaded
   models on a free account.
4. Click **Build** and unzip the download.

The zip contains three folders: `edge-impulse-sdk`, `model-parameters`
and `tflite-model`.

### 3. Set up the project

```bash
git clone https://github.com/edgeimpulse/example-standalone-inferencing-zephyr
cd example-standalone-inferencing-zephyr
```

Copy these into it:

| Copy | To |
|---|---|
| `edge-impulse-sdk`, `model-parameters`, `tflite-model` from the zip | the project root |
| `bs_features.c`, `bs_features.h`, `bs_feature_tables.h` from this folder | `src/` |
| `main.cpp` from this folder | `src/main.cpp`, replacing the one that is there |

### 4. Edit one line

In `CMakeLists.txt`, replace the last line

```cmake
target_sources(app PRIVATE src/main.cpp)
```

with

```cmake
target_sources(app PRIVATE src/main.cpp src/bs_features.c)
```

### 5. Build and flash

```bash
west build -b nrf5340dk/nrf5340/cpuapp
west flash
```

On nRF Connect SDK versions older than 2.7, the board name is
`nrf5340dk_nrf5340_cpuapp`.

### 6. Read the output

Open the board's serial port at 115200 baud. After a few seconds, and
then every few seconds, it prints:

```
FISC-Net-SP whole-system benchmark
features: 120 ms per second of audio | model: 377 ms per inference (SDK: 377 ms) | total: 497 ms per second of audio
    first outputs: 0.012 0.008 0.016 0.020
```

The numbers above are placeholders to show the format, not expected
results.

## What the numbers mean

| Number | Meaning |
|---|---|
| `features` | Time to turn one second of audio into model input |
| `model` | Time for one run of the neural network, timed by the benchmark |
| `SDK` | The same run, timed by Edge Impulse's own timer; should agree with `model` |
| `total` | Processing time per second of audio, with the network run once per second |

**The board keeps up with live audio if `total` is below 1000 ms.**

The `first outputs` line only shows that the model ran. The input is
generated noise, so the values are not detections.

## What to report back

Please send:

1. Five or more consecutive output lines, copied as text.
2. The nRF Connect SDK version.
3. The exact board and build command used.
4. The memory summary that `west build` prints at the end (flash and RAM used).
5. Anything you had to change to make it build or run.

## If something goes wrong

| Problem | What to try |
|---|---|
| Build error mentioning `freeform` or `ei_set_freeform_output` | The Edge Impulse library version differs from the one the benchmark was written against. Send the full error. |
| Build error: `bs_feature_tables.h` not found | The three feature files are not all in `src/`. |
| Link error: RAM overflow | The model needs about 232 KB of working memory and the feature code about 47 KB. Send the memory summary. |
| Prints `Model input is ... values, the feature code makes ...` | The model in Edge Impulse is not the one that matches `bs_feature_tables.h`. This setup is 8000 values: the 2 s model with the files from this folder. |
| Prints `run_classifier returned:` with a non-zero number, or resets | Usually not enough stack or heap. In `prj.conf`, raise `CONFIG_MAIN_STACK_SIZE` to `16384`; if it still fails, add `CONFIG_HEAP_MEM_POOL_SIZE=262144`. |
| `model` is near 750 ms, not 377 ms | The processor is running at 64 MHz, not 128 MHz. Note it in your report; the result is still useful. |
| No serial output | Check the port and 115200 baud, then press the board's reset button. |

For any error not listed, send the complete build or serial output.

## Background

The detector works in two stages:

```
8 kHz audio --> feature extraction (bs_features.c) --> model (Edge Impulse library) --> 200 probabilities
```

- **Feature extraction** filters the audio to 80–2000 Hz and, every
  10 ms, computes 40 log-Mel band energies. Once per second it hands the
  model the last 2 seconds: 200 frames of 40 values.
- **The model** returns one bowel-sound probability for each of those
  200 frames.

Edge Impulse only knows about the second stage, so its 377 ms estimate
leaves out the feature extraction. This test measures both on the board.

Not covered by this test: the microphone driver, converting the
microphone's sample rate to 8 kHz, Bluetooth, and turning the
probabilities into detected events.
