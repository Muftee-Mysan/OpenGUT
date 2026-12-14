# Board files

Downloads recordings from an OpenGUT board's SD card over Bluetooth, so you don't have to take the card out. It needs firmware 2.0.0 or later.

## Setup
```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## Use
Disconnect the OpenGUT Live app first: a board takes one connection at a time. The board must be idle (no recording, loopback or playback).

```bash
python board_files.py list   --name OpenGUT-XXXX                    # files on the card
python board_files.py get    REC/rec0001.wav --name OpenGUT-XXXX    # one file
python board_files.py getall --name OpenGUT-XXXX --out data         # every recording + its _imu.csv
python board_files.py analyze REC/rec0001.wav --name OpenGUT-XXXX --csv events.csv   # bowel-sound classifier, run on the board
```

- **Speed:** about 60–70 kB/s, roughly the length of the recording (a 10-minute recording takes about 10 minutes).
- **Resume:** an interrupted download is kept as `name.part`. Run the same command again and it continues from where it stopped. Files already downloaded are skipped.
- **A recording started on the board** (Button 2 or the app) stops the download: the recorder always has the card first.
- **`card read error`** partway through a file means the file is damaged on the card from that point, usually a recording cut off by a power loss. The part before it is kept in `name.part`.

## Bowel-sound analysis on the board
`analyze` runs the firmware's classifier (`Firmware/src/bs_classify.c`) on a recording on the card and prints each bowel-sound event as it is found, then the count per type (SB, MB, CRS, HS, CS, UNC) and how long it took. `--csv` saves the events. About 1.5–2× faster than real time (most of it reading the card). It gives the same events as `Firmware/tools/bs_pc` on the PC with the same file.
