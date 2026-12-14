# bs_pc: run the board's bowel-sound classifier on the PC

`bs_pc` runs the firmware's own C code (`src/bs_classify.c`, no ML) on
device WAV files (16 kHz, 16-bit, left = ambient, right = body). It writes the
events in the same CSV layout as `classify_bs.py`, so the two can be compared
before the code is trusted on the board.

## Build

From this folder:

```
gcc -O2 -o bs_pc bs_pc.c ../../src/bs_classify.c -I../../src -lm
```

On Windows, use MinGW gcc (same command, gives `bs_pc.exe`) or the Visual
Studio prompt: `cl /O2 bs_pc.c ..\..\src\bs_classify.c /I..\..\src`.

## Run and compare with the script

```
./bs_pc data/rec0048.wav --out results
python classify_bs.py data/rec0048.wav --model-thr -1 --out results
python compare.py results/rec0048_bs_events.csv results/rec0048_bs_events_c.csv
```

`--model-thr -1` switches the script's FISC-net check off, so both use only
signal features. Leave out `--reference` (the board uses the adaptive
threshold).

`compare.py` matches the events of both files and prints how many agree, the
start-time difference, and which types differ.

## Expected differences

The board only sees the past, so it can't do everything exactly as the script:

- **Background level:** the board uses the last 5 s; the script uses 2.5 s
  before and 2.5 s after. During and just after long loud sounds (several
  seconds), the two find slightly different events.
- **Harmonic test:** a 2048-point FFT (7.8 Hz bins) instead of 8192, and the
  average spectrum so far instead of the whole recording. Scores are within
  about 3 dB, and f0 within a few Hz.
- **Times:** a few ms later (normal causal filters instead of zero-phase).

On synthetic test recordings, 94–96 % of the events both found got the same
type or rejection, with start times 1–2 ms apart.
