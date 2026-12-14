"""Update OpenGUT firmware over Bluetooth from a PC.

Uses the MCUboot / mcumgr SMP service built into the firmware from v2.0.0.

    python ota_update.py list                       # find boards
    python ota_update.py info   [--name OpenGUT-3846]
    python ota_update.py upload zephyr.signed.bin [--name OpenGUT-3846]

`upload` sends the image, marks it for a TEST boot and resets the board.
MCUboot swaps it in; the new firmware confirms itself once Bluetooth is up.
If it never confirms (crash, hang, no Bluetooth), the next reset swaps the
old firmware back. `info` shows both slots so you can see what happened.

The board refuses an upload while it is recording or streaming, and blocks
the switches while an upload is running.
"""

import argparse
import asyncio
import sys
import time

from bleak import BleakScanner
from smpclient import SMPClient
from smpclient.generics import error, success
from smpclient.requests.image_management import ImageStatesRead, ImageStatesWrite
from smpclient.requests.os_management import ResetWrite
from smpclient.transport.ble import SMPBLETransport

NAME_PREFIX = "OpenGUT-"


async def find_board(name: str | None, timeout: float = 8.0):
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    boards = []
    for dev, adv in found.values():
        dev_name = dev.name or adv.local_name or ""
        if dev_name.startswith(NAME_PREFIX):
            boards.append((dev_name, dev.address, adv.rssi))
    boards.sort(key=lambda b: -b[2])
    if name:
        boards = [b for b in boards if b[0] == name]
    return boards


async def pick_board(name: str | None):
    boards = await find_board(name)
    if not boards:
        sys.exit(f"No board found{' named ' + name if name else ''}. Is it on and not connected to the app?")
    if len(boards) > 1 and not name:
        listing = ", ".join(b[0] for b in boards)
        sys.exit(f"Several boards found ({listing}): pick one with --name")
    print(f"Using {boards[0][0]} ({boards[0][1]}, {boards[0][2]} dBm)")
    return boards[0][1]


def print_slots(response) -> None:
    for img in response.images:
        flags = [f for f in ("active", "confirmed", "pending", "permanent") if getattr(img, f, False)]
        print(f"  slot {img.slot}: v{img.version}  {' '.join(flags) or '-'}  hash {bytes(img.hash).hex()[:16]}")


async def cmd_list(_args) -> None:
    boards = await find_board(None)
    if not boards:
        print("No OpenGUT boards advertising.")
    for name, addr, rssi in boards:
        print(f"{name:16} {addr}  {rssi} dBm")


async def cmd_info(args) -> None:
    address = await pick_board(args.name)
    async with SMPClient(SMPBLETransport(), address, timeout_s=10.0) as client:
        r = await client.request(ImageStatesRead())
        if not success(r):
            sys.exit(f"Image state read failed: {r}")
        print_slots(r)


async def cmd_upload(args) -> None:
    with open(args.image, "rb") as f:
        image = f.read()
    address = await pick_board(args.name)

    async with SMPClient(SMPBLETransport(), address, timeout_s=10.0) as client:
        print("Before:")
        r = await client.request(ImageStatesRead())
        print_slots(r)

        print(f"Uploading {len(image)} bytes...")
        start = time.monotonic()
        last_pct = -1
        async for offset in client.upload(image):
            pct = offset * 100 // len(image)
            if pct != last_pct:
                rate = offset / max(time.monotonic() - start, 1e-3) / 1024
                print(f"\r  {pct:3d}%  {rate:5.1f} kB/s", end="", flush=True)
                last_pct = pct
        print(f"\nUploaded in {time.monotonic() - start:.0f} s")

        r = await client.request(ImageStatesRead())
        print_slots(r)
        new = next((i for i in r.images if i.slot == 1), None)
        if new is None:
            sys.exit("The new image is not in slot 1; not resetting.")

        r = await client.request(ImageStatesWrite(hash=new.hash, confirm=False))
        if error(r):
            sys.exit(f"Marking the image for test failed: {r}")
        print("Marked for a test boot.")

        if args.no_reset:
            print("Not resetting (--no-reset). The swap happens at the next reset.")
            return
        await client.request(ResetWrite())
        print("Reset sent. The board swaps images (about 20-40 s), then reconnect and run `info`.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list OpenGUT boards in range")
    s = sub.add_parser("info", help="show the firmware in both slots")
    s.add_argument("--name", help="board name, e.g. OpenGUT-3846")
    s = sub.add_parser("upload", help="upload a signed image (zephyr.signed.bin)")
    s.add_argument("image")
    s.add_argument("--name", help="board name, e.g. OpenGUT-3846")
    s.add_argument("--no-reset", action="store_true", help="upload and mark, but do not reset")
    args = p.parse_args()
    asyncio.run({"list": cmd_list, "info": cmd_info, "upload": cmd_upload}[args.cmd](args))


if __name__ == "__main__":
    main()
