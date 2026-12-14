"""Download recordings from an OpenGUT board's SD card over Bluetooth.

    python board_files.py list   [--name OpenGUT-3846]
    python board_files.py get    REC/rec0001.wav [--name ...] [--out folder]
    python board_files.py getall [--name ...] [--out folder]   # every recording + its _imu.csv
    python board_files.py analyze REC/rec0001.wav [--name ...] [--csv events.csv]
                                                   # bowel-sound classifier on the board

Needs firmware 2.0.0 or later. The board must be idle (no recording,
playback or loopback); a download stops if a mode starts. An interrupted
download resumes where it stopped when you run the same command again.
"""

import argparse
import asyncio
import os
import struct
import sys
import time

from bleak import BleakClient, BleakScanner

UUID = lambda i: f"4f47{i:04x}-7e2b-4c5e-9b3a-2d6f70656e47"
CONTROL, RESPONSE = UUID(3), UUID(5)
OP_LIST, OP_READ, OP_CANCEL, OP_SIZE, OP_ANALYZE = 0x20, 0x22, 0x23, 0x24, 0x25
BS_TYPES = ["SB", "MB", "CRS", "HS", "CS", "UNC"]
BS_REJECT = ["", "ambient", "click", "too long"]
NAME_PREFIX = "OpenGUT-"
ERRNO = {-2: "no such file", -5: "card read error (the file is damaged on the card from this point)", -16: "board busy (a mode is running)", -22: "invalid name",
         -4: "cancelled", -13: "Response notifications off", -116: "timed out"}


class Board:
    def __init__(self, client: BleakClient):
        self.client = client
        self.queue: asyncio.Queue = asyncio.Queue()
        self.request_id = 0

    async def start(self):
        await self.client.start_notify(RESPONSE, lambda _c, d: self.queue.put_nowait(bytes(d)))

    async def command(self, opcode: int, args: bytes = b"") -> int:
        self.request_id = (self.request_id + 1) & 0xFF
        while not self.queue.empty():
            self.queue.get_nowait()
        await self.client.write_gatt_char(CONTROL, bytes([opcode, self.request_id]) + args, response=True)
        return self.request_id

    async def replies(self, opcode: int, request_id: int, timeout: float = 10.0):
        """Yields (result, payload) until a final reply (result <= 0)."""
        while True:
            msg = await asyncio.wait_for(self.queue.get(), timeout)
            if len(msg) < 3 or msg[0] != opcode or msg[1] != request_id:
                continue
            result = struct.unpack("b", msg[2:3])[0]
            yield result, msg[3:]
            if result <= 0:
                return

    async def list(self):
        rid = await self.command(OP_LIST)
        files = []
        async for result, p in self.replies(OP_LIST, rid):
            if result == 1:
                _idx, size = struct.unpack_from("<HI", p)
                files.append((p[6:].decode(errors="replace"), size))
            elif result < 0:
                raise RuntimeError(f"list failed: {ERRNO.get(result, result)}")
        return files

    async def size(self, name: str):
        rid = await self.command(OP_SIZE, name.encode())
        async for result, p in self.replies(OP_SIZE, rid):
            if result == 0:
                return struct.unpack_from("<I", p)[0]
            if result == -2:
                return None
            raise RuntimeError(f"{name}: {ERRNO.get(result, result)}")

    async def download(self, name: str, path: str) -> None:
        total = await self.size(name)
        if total is None:
            raise FileNotFoundError(name)
        part = path + ".part"
        offset = os.path.getsize(part) if os.path.exists(part) else 0
        if os.path.exists(path) and os.path.getsize(path) == total:
            print(f"{name}: already downloaded")
            return
        if offset > total:
            offset = 0
        print(f"{name}: {total / 1e6:.2f} MB" + (f", resuming at {offset / 1e6:.2f} MB" if offset else ""))

        start, done, last = time.monotonic(), offset, 0.0
        with open(part, "r+b" if offset else "wb") as f:
            f.seek(offset)
            rid = await self.command(OP_READ, struct.pack("<I", offset) + name.encode())
            async for result, p in self.replies(OP_READ, rid):
                if result == 1:
                    pos = struct.unpack_from("<I", p)[0]
                    if pos != done:
                        raise RuntimeError(f"gap at {done} (got {pos})")
                    f.write(p[4:])
                    done += len(p) - 4
                    now = time.monotonic()
                    if now - last > 0.5:
                        rate = (done - offset) / max(now - start, 1e-3) / 1024
                        print(f"\r  {done * 100 // max(total, 1):3d}%  {rate:6.1f} kB/s", end="", flush=True)
                        last = now
                elif result == 0:
                    size, sent = struct.unpack_from("<II", p)
                    if done != size:
                        raise RuntimeError(f"incomplete: {done} of {size} bytes")
                elif result < 0:
                    raise RuntimeError(f"stopped: {ERRNO.get(result, result)}")
        os.replace(part, path)
        secs = time.monotonic() - start
        print(f"\r  100%  {(done - offset) / max(secs, 1e-3) / 1024:6.1f} kB/s, {secs:.0f} s -> {path}")


def parse_event(m: bytes) -> dict:
    """36-byte event message (Firmware/src/bs_classify.h, BS_MSG_VERSION 1)."""
    (ver, session, typ, rej, seq, start, dur, f0, harm, peak, amb, npulse,
     analysed) = struct.unpack_from("<BBBBIIHHbbBBI", m)
    return {"seq": seq, "start_s": start / 1000, "dur_ms": dur,
            "type": BS_TYPES[typ] if typ < len(BS_TYPES) else "-",
            "rejected": BS_REJECT[rej] if rej < len(BS_REJECT) else str(rej),
            "f0_hz": f0 or "", "harmonic_db": "" if harm == -128 else harm,
            "peak_db": peak, "ambient_pct": amb, "pulses": npulse}


async def analyze(board: "Board", name: str, csv_path: str | None) -> None:
    rid = await board.command(OP_ANALYZE, name.encode())
    events = []
    async for result, p in board.replies(OP_ANALYZE, rid, timeout=30.0):
        if result == 1 and p[0] == 0:
            done, total = struct.unpack_from("<II", p, 1)
            print(f"\r  {done / 1000:6.1f} / {total / 1000:.1f} s analysed", end="", flush=True)
        elif result == 1 and p[0] == 1:
            ev = parse_event(p[1:])
            events.append(ev)
            if not ev["rejected"]:
                print(f"\r  {ev['start_s']:8.2f} s  {ev['type']:4} {ev['dur_ms']:5d} ms  "
                      f"{ev['pulses']} pulse(s)  peak {ev['peak_db']} dB" + " " * 10)
        else:
            ms, n = struct.unpack_from("<II", p)
            kept = struct.unpack_from("<6H", p, 8)
            took = struct.unpack_from("<I", p, 20)[0] if len(p) >= 24 else 0
            if result < 0:
                print(f"\nStopped: {ERRNO.get(result, result)}")
            print(f"\n{ms / 1000:.1f} s of audio in {took / 1000:.1f} s "
                  f"({ms / max(took, 1):.1f}x real time), {n} events, kept: "
                  + ", ".join(f"{t} {k}" for t, k in zip(BS_TYPES, kept)))
            if len(p) >= 32:
                cls, rd = struct.unpack_from("<II", p, 24)
                print(f"classifier {cls / 1000:.1f} s = {100 * cls / max(ms, 1):.0f} % of one CPU in real time; "
                      f"card reads {rd / 1000:.1f} s")
    if csv_path:
        import csv
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(events[0].keys()) if events else ["seq"])
            w.writeheader()
            w.writerows(events)
        print(f"Events written to {csv_path}")


async def connect(name: str | None) -> BleakClient:
    found = await BleakScanner.discover(timeout=8.0, return_adv=True)
    boards = sorted(((d.name or a.local_name or "", d.address, a.rssi) for d, a in found.values()
                     if (d.name or a.local_name or "").startswith(NAME_PREFIX)), key=lambda b: -b[2])
    if name:
        boards = [b for b in boards if b[0] == name]
    if not boards:
        sys.exit("No board found. Is it on, and the app disconnected?")
    if len(boards) > 1 and not name:
        sys.exit("Several boards found (" + ", ".join(b[0] for b in boards) + "): pick one with --name")
    print(f"Connecting to {boards[0][0]}...")
    client = BleakClient(boards[0][1], timeout=20.0)
    await client.connect()
    return client


async def main(args) -> None:
    client = await connect(args.name)
    try:
        board = Board(client)
        await board.start()
        if args.cmd == "list":
            for name, size in await board.list():
                print(f"{size / 1e6:9.2f} MB  {name}")
            return
        if args.cmd == "analyze":
            await analyze(board, args.file, args.csv)
            return
        os.makedirs(args.out, exist_ok=True)
        if args.cmd == "get":
            names = [args.file]
        else:
            names = []
            for name, _size in await board.list():
                if name.upper().startswith("REC/"):
                    names += [name, name[:-4] + "_imu.csv"]
        for name in names:
            local = os.path.join(args.out, os.path.basename(name))
            try:
                await board.download(name, local)
            except FileNotFoundError:
                if not name.endswith("_imu.csv"):
                    print(f"{name}: not on the card")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["list", "get", "getall", "analyze"])
    p.add_argument("file", nargs="?", help="for get: a name as `list` shows it, e.g. REC/rec0001.wav")
    p.add_argument("--name", help="board name, e.g. OpenGUT-3846")
    p.add_argument("--out", default="downloads", help="folder for downloaded files (default: downloads)")
    p.add_argument("--csv", help="for analyze: also write the events to this CSV file")
    a = p.parse_args()
    if a.cmd in ("get", "analyze") and not a.file:
        p.error(f"{a.cmd} needs a file name")
    asyncio.run(main(a))
