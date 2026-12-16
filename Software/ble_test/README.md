# Bluetooth link tests (PC)

Measures the OpenGUT Bluetooth link from a PC: command latency, live-stream
throughput, loss and jitter, file-download throughput, and end-to-end audio
latency.

| Test | Measures | Needs |
|---|---|---|
| `ping` | Round trip of a tiny command; half of it ≈ one-way radio + stack latency | Firmware with the echo command (`0x41`) |
| `stream` | 4 kHz stereo live stream: throughput, lost frames, board sent/dropped counters, link jitter, audio age | Any v2.x firmware |
| `download` | Fastest real transfer: downloads one SD file | Board idle (no mode running) |
| `latency` | End to end: from a clap to the PC receiving the same clap from the board | PC microphone, `numpy`, `sounddevice` |

These numbers describe the link to **this PC**. Phones choose their own
connection settings (Android about 7.5–15 ms, iPhone 15–30 ms), so repeat
the important cases with a phone (Android HCI snoop log, or later from the app).

## Setup (once)

```powershell
cd Software\ble_test
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Close the OpenGUT Live app (the board takes one connection at a time) and
turn on the PC's Bluetooth.

## Running

```powershell
python ble_link_test.py list
python ble_link_test.py ping     --label "pc 1m"
python ble_link_test.py stream   --seconds 120 --label "pc 1m"
python ble_link_test.py download --label "pc 1m"
python ble_link_test.py latency  --seconds 30 --label "pc 1m"
```

Common options: `--name OpenGUT-1A2B` (when several boards are on),
`--label "..."` (the test condition, saved with the results).

More options:

- `ping --count 1000 --interval 0.02 --size 100 --with-response`
- `stream --wav` saves the received audio (lost frames as silence)
- `download --file REC/rec0001.wav --save` (default: the largest WAV up to `--max-mb`, 10 MB). The file is only read to time the transfer; it is not saved unless you add `--save`, and nothing on the card changes.
- `latency --channel body` uses the body mic instead of the ambient mic

### Latency test

Put the board and the PC microphone side by side (within about 30 cm), start
the test and clap, or tap a pen on the table, sharply **once every 2 seconds**
until it ends. The script finds each click in the PC microphone and in the
audio from the board, and reports the delay between them.

Keep the room quiet otherwise. If few clicks are matched, clap louder or
check that the right microphone is Windows' default input.

## Results

Each run makes a folder in `results/`:

- `summary.json`: all figures
- `ping.csv`, `packets.csv` + `status.csv`, `chunks.csv`, `clicks.csv`: every
  measurement, for your own plots
- `stream.wav` / the downloaded file when asked for

and adds one line to `results/summary_<test>.csv`, so all runs of one test
can be compared in a spreadsheet.

### Reading the figures

**ping** `round_trip` median / p95 / max. Two connection intervals plus
processing is normal. Timeouts mean lost or very late replies.

**stream**
- `throughput_kbps`: must stay above `audio_kbps_needed` (128) plus headers.
- `frames_lost`, `loss_percent`, `gaps`, `longest_gap_ms`: audio that never
  arrived. Compare with `board_dropped_packets`: if the board dropped about
  the same, its send queue overflowed (the link could not keep up); if it
  dropped none, the loss happened later.
- `link_delay_spread`: how much later than the best packets each packet
  arrives, from the moment the board could send it. This is the radio and
  Bluetooth-stack jitter. A growing p99/max means a queue is building up.
- `audio_age_spread`: the same from the moment the audio was captured. It
  also holds the board's 100 ms block buffering (the firmware sends audio
  in 100 ms PDM blocks), so 0–100 ms is expected here.
- `clock_drift_ppm`: board audio clock vs PC clock, removed from the above.

**download** `throughput_kbps` (whole transfer) and `throughput_steady_kbps`
(after the first data). This is the most the link carries with this PC.

**latency** `end_to_end` median / min / max: sound in the room → data on the
PC. It includes the board's 100 ms block buffering, so expect the values to
spread over about 100 ms.

## Suggested test plan

Run each case 3 times; use labels like `"pc 1m table"`.

| Case | Change |
|---|---|
| Reference | Board on the table, 1 m from the PC |
| Distance | 3 m, 5 m, another room |
| On the body | Board worn on the abdomen, PC 1–2 m away, behind the body |
| Board busy | Start a recording first (stream and ping only; download needs an idle board) |
| Interference | Next to a busy Wi-Fi router / other Bluetooth devices |

For each case keep: throughput, loss %, link jitter p95, ping median/p95,
end-to-end latency median, RSSI.

## Simulated board

`sim_test.py` runs every test against a simulated board (no Bluetooth) and
checks the latency result against known truth. Use it after changing the
script: `python sim_test.py`.
