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
```

- **Speed:** about 60–70 kB/s, roughly the length of the recording (a 10-minute recording takes about 10 minutes).
- **Resume:** an interrupted download is kept as `name.part`. Run the same command again and it continues from where it stopped. Files already downloaded are skipped.
- **A recording started on the board** (Button 2 or the app) stops the download: the recorder always has the card first.
- **`card read error`** partway through a file means the file is damaged on the card from that point, usually a recording cut off by a power loss. The part before it is kept in `name.part`.
