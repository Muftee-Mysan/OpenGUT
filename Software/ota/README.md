# OTA update tool

Updates an OpenGUT board's firmware over Bluetooth from a PC. It needs firmware v2.0.0 or later on the board. Older firmware has no bootloader: flash v2.0.0 once with the DK (see [`../../Firmware/README.md`](../../Firmware/README.md)).

## Setup
```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## Use
Close the OpenGUT Live app (or disconnect it) first: a board takes one connection at a time.

```bash
python ota_update.py list                                  # boards in range
python ota_update.py info   --name OpenGUT-XXXX            # firmware in both slots
python ota_update.py upload zephyr.signed.bin --name OpenGUT-XXXX
```

Use `zephyr.signed.bin` from a release (`OpenGUT-Firmware-vX.Y.Z-board-v3-update.bin`) or from your build (`build_v3/Firmware/zephyr/zephyr.signed.bin`). **Not** the `.hex`.

`upload` sends the image, marks it for a test boot and restarts the board. The board then swaps the firmware (LEDs off for about 20–40 s) and starts the new version, which confirms itself once Bluetooth is up. Run `info` afterwards: the new version should show `active confirmed` in slot 0. If the new firmware fails, the board goes back to the old one by itself.

The image must be signed with the same key as the board's bootloader: a release board only takes release images, a development board only takes development images (see *Signing key* in the Firmware README).
