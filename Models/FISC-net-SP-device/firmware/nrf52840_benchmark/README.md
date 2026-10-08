# Whole-system speed test on the nRF52840

This is the nRF52840 version of the speed test in
[`../zephyr_benchmark`](../zephyr_benchmark/README.md). It measures how
long the bowel-sound detector takes on the real board, audio feature
extraction plus neural network, and whether the board can keep up with
live audio.

The nRF52840 has half the RAM (256 KB) and half the clock speed (64 MHz)
of the nRF5340, and the standard model does not fit in it. This setup
uses a smaller variant: **the same trained network, run on 1 second of
audio at a time, not 2**. That halves the model's memory and its work
per second of audio.

**Status:** the program has not been built or run on a board yet. The
feature code is tested on a PC against the Python version, and the
model's accuracy is measured (see [Accuracy](#accuracy-of-the-1-s-model)).

Everything for this test except the model is in this folder. **Do not
mix it with the nRF5340 setup:** the model file and `bs_feature_tables.h`
here belong together and differ from the nRF5340 ones. `bs_features.c`,
`bs_features.h` and `main.cpp` are copies of the shared files.

## What you need

| Item | Where |
|---|---|
| nRF52840 DK | Zephyr also supports the Arduino Nano 33 BLE; see [Other boards](#other-boards) |
| nRF Connect SDK | Installed and able to build and flash a sample |
| Edge Impulse account | Free |
| The model file | `ei_fiscnet_sp_1s_int8_full.tflite`. Not in git; ask for it |
| Feature code and its constants | `bs_features.c`, `bs_features.h`, `bs_feature_tables.h` in this folder |
| Benchmark program | `main.cpp` in this folder |

## Steps

### 1. Put the model into Edge Impulse

Use a new project, or a new impulse in the existing one, so the nRF5340
model stays as it is.

1. On the Dashboard, choose **Upload your model**.
2. Upload `ei_fiscnet_sp_1s_int8_full.tflite`, with performance profiling
   for the **Nordic nRF52840 DK**.
3. Set **Model input** to **Other** and **Model output** to **Freeform**.
   The shapes shown should be (100, 40, 1) and (100, 1).
4. In the **On-device performance** box, set **Engine** to
   **TensorFlow Lite** and note the three numbers.
5. Click **Save model** and wait until the dot next to **Upload model**
   in the sidebar turns green.

### 2. Download the model as a C++ library

1. Open **Deployment**.
2. Choose **C++ library**, with the quantized (int8) model and the
   **TensorFlow Lite** engine.
3. Click **Build** and unzip the download.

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
west build -b nrf52840dk/nrf52840
west flash
```

On nRF Connect SDK versions older than 2.7, the board name is
`nrf52840dk_nrf52840`.

### 6. Read the output

Open the board's serial port at 115200 baud. Every few seconds it prints
a line in this format (the numbers here are placeholders):

```
FISC-Net-SP whole-system benchmark
features: 250 ms per second of audio | model: 400 ms per inference (SDK: 400 ms) | total: 650 ms per second of audio
    first outputs: 0.012 0.008 0.016 0.020
```

## What the numbers mean

| Number | Meaning |
|---|---|
| `features` | Time to turn one second of audio into model input |
| `model` | Time for one run of the neural network on 1 s of audio |
| `SDK` | The same run, timed by Edge Impulse's own timer; should agree with `model` |
| `total` | Processing time per second of audio |

**The board keeps up with live audio if `total` is below 1000 ms.**

The `first outputs` line only shows that the model ran. The input is
generated noise, so the values are not detections.

## What to report back

1. Five or more consecutive output lines, copied as text.
2. The three Edge Impulse estimates from step 1 (time, RAM, flash).
3. The nRF Connect SDK version, the board and the build command.
4. The memory summary that `west build` prints at the end.
5. Anything you had to change to make it build or run.

## If something goes wrong

| Problem | What to try |
|---|---|
| Prints `Model input is ... values, the feature code makes ...` | Files from the two setups are mixed. This setup is 4000 values: the 1 s model with the files from this folder. |
| Link error: RAM overflow | Send the memory summary. The board has 256 KB; the model needs about 120 KB (Edge Impulse's estimate, TensorFlow Lite engine), the feature code about 43 KB, and Edge Impulse's library a further 16 KB for the model input. |
| Prints `run_classifier returned:` with a non-zero number, or resets | Usually not enough stack or heap. In `prj.conf`, raise `CONFIG_MAIN_STACK_SIZE` to `16384`; if it still fails, add `CONFIG_HEAP_MEM_POOL_SIZE=131072`. |
| Build error mentioning `freeform` or `ei_set_freeform_output` | The Edge Impulse library version differs from the one the benchmark was written against. Send the full error. |
| Build error: `bs_feature_tables.h` not found | The three feature files are not all in `src/`. |
| No serial output | Check the port and 115200 baud, then press the board's reset button. |

For any error not listed, send the complete build or serial output.

## Other boards

The Arduino Nano 33 BLE uses the same nRF52840 chip. Zephyr supports it
as `arduino_nano_33_ble`, so the same project should build with
`west build -b arduino_nano_33_ble`; flashing goes through the Arduino
bootloader and not `west flash` with a debugger. This has not been tried.

## Accuracy of the 1 s model

Running on 1 s at a time gives the network less surrounding audio near
the start and end of each clip, and frames are no longer scored twice
and averaged. Measured on the data-2 recordings, with the same weights:

| | 2 s clips, 50% overlap | 1 s clips, float | 1 s clips, int8 |
|---|---|---|---|
| Test frame AUC | 0.771 | 0.764 | 0.764 |
| Test average precision | 0.666 | 0.659 | 0.656 |
| Test event F1 | 0.816 | 0.809 | 0.809 |
| Validation frame AUC | 0.869 | 0.862 | 0.862 |
| Validation event F1 | 0.912 | 0.905 | 0.903 |

The loss is under 0.01 on every measure. These come from one validation
and one test recording, so they show the size of the effect, not an
exact figure. `export_nrf52840.py` in the folder two levels up
regenerates them into `models_floor_1s/comparison.csv`.

## Regenerating the files

The model, the constants header in this folder and the accuracy table
are all produced by one script, from the trained model in `models_floor/`.
It also refreshes this folder's copies of `bs_features.c`,
`bs_features.h` and `main.cpp`:

```bash
cd Models/FISC-net-SP-device
../FISC-net/fisc-net/bin/python export_nrf52840.py
```

It also re-checks the C feature code against Python with the new
constants and ends with `RESULT: C matches Python`.
