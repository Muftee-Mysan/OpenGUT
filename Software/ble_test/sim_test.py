"""Runs ble_link_test.py against a simulated OpenGUT board (no Bluetooth).

The fake board follows the firmware's protocol (ble.c / ble_file.c / PDM.c):
echo 0x41, live stream in 100 ms PDM blocks cut into 60-frame packets with a
32-bit frame index, status notifications every second, file list/download.
Known truths (link delay, dropped packets, click times) are compared with
what the script reports.
"""
import argparse
import asyncio
import math
import random
import struct
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import numpy as np

import ble_link_test as blt

random.seed(1)
TRUTH = {"clicks": [], "dropped": set(), "click_arrivals": {}}
LINK_DELAY = (0.008, 0.030)      # one-way, seconds
DRIFT_PPM = 40.0                 # board audio clock vs PC
CLICK_EVERY = 2.0


class FakeBoard:
    def __init__(self):
        self.notify = {}
        self.stream_task = None
        self.status_task = None
        self.sent = 0
        self.dropped = 0
        self.files = [("REC/rec0001.wav", 300_000), ("stim.wav", 12_345)]
        self.t_boot = time.perf_counter()
        self.loop = None
        self.last_audio = 0.0

    def deliver(self, uuid, data, delay):
        cb = self.notify.get(uuid)
        if cb is not None:
            self.loop.call_later(delay, cb, None, bytearray(data))

    def link(self):
        return random.uniform(*LINK_DELAY)

    async def status_loop(self):
        while True:
            data = struct.pack("<BBBBHHII", 3, 0x01 if self.stream_task else 0, 0, 2, 4000, 16000,
                               self.sent, self.dropped)
            self.deliver(blt.STATUS_UUID, data, self.link())
            await asyncio.sleep(1.0)

    async def stream_loop(self, t_start):
        frame = 0
        fill = []
        block = 0
        while True:
            block_end = t_start + (block + 1) * 0.1 * (1 + DRIFT_PPM * 1e-6)
            await asyncio.sleep(max(0.0, block_end - time.perf_counter()))
            for i in range(400):
                f = block * 400 + i
                t_capture = t_start + f / 4000 * (1 + DRIFT_PPM * 1e-6)
                amb = int(30 * math.sin(f))                      # quiet noise
                for tc in TRUTH["clicks"]:
                    if 0 <= t_capture - tc < 0.003:
                        amb = 12000
                fill.append(struct.pack("<hh", amb, 5))
            block += 1
            while len(fill) >= 60:
                pkt = struct.pack("<I", frame) + b"".join(fill[:60])
                del fill[:60]
                pid = frame // 60
                if pid in (500, 501, 777):                       # queue overflow on the board
                    self.dropped += 1
                    TRUTH["dropped"].add(pid)
                else:
                    self.sent += 1
                    now = time.perf_counter()
                    # a BLE link delivers in order: never before the previous packet
                    at = max(now + self.link(), self.last_audio + 0.0015)
                    self.last_audio = at
                    for tc in TRUTH["clicks"]:
                        f_click = math.ceil((tc - t_start) / (1 + DRIFT_PPM * 1e-6) * 4000)
                        if frame <= f_click < frame + 60:
                            TRUTH["click_arrivals"][tc] = at
                    self.deliver(blt.AUDIO_UUID, pkt, at - now)
                frame += 60

    async def write(self, data):
        op, rid, args = data[0], data[1], bytes(data[2:])
        if op == blt.OP_ECHO:
            await asyncio.sleep(self.link())
            up = int((time.perf_counter() - self.t_boot) * 1e6)
            self.deliver(blt.RESPONSE_UUID, bytes([op, rid, 0]) + args + struct.pack("<Q", up), self.link())
        elif op == blt.OP_STREAM_START:
            self.sent = self.dropped = 0
            self.stream_task = asyncio.ensure_future(self.stream_loop(time.perf_counter()))
            self.deliver(blt.RESPONSE_UUID, bytes([op, rid, 0]), self.link())
        elif op == blt.OP_STREAM_STOP:
            if self.stream_task:
                self.stream_task.cancel()
                self.stream_task = None
            self.deliver(blt.RESPONSE_UUID, bytes([op, rid, 0]), self.link())
        elif op == blt.OP_LIST_FILES:
            for i, (name, size) in enumerate(self.files):
                self.deliver(blt.RESPONSE_UUID, bytes([op, rid, 1]) + struct.pack("<HI", i, size) + name.encode(),
                             self.link())
            self.deliver(blt.RESPONSE_UUID, bytes([op, rid, 0]) + struct.pack("<H", len(self.files)), 0.05)
        elif op == blt.OP_READ_FILE:
            name = args[4:].decode()
            size = dict(self.files)[name]
            asyncio.ensure_future(self.send_file(rid, size))
        elif op == blt.OP_CANCEL_FILE:
            pass

    async def send_file(self, rid, size):
        pos = 0
        t = 0.02
        while pos < size:
            n = min(237, size - pos)
            body = bytes((pos + k) & 0xFF for k in range(n))
            t += 0.0025                                            # ~760 kbps
            self.deliver(blt.RESPONSE_UUID, bytes([0x22, rid, 1]) + struct.pack("<I", pos) + body, t)
            pos += n
        self.deliver(blt.RESPONSE_UUID, bytes([0x22, rid, 0]) + struct.pack("<II", size, size), t + 0.01)


BOARD = FakeBoard()


class FakeClient:
    def __init__(self, address, timeout=10.0):
        self.address = address
        self.mtu_size = 247

    async def connect(self):
        BOARD.loop = asyncio.get_running_loop()
        BOARD.status_task = asyncio.ensure_future(BOARD.status_loop())

    async def disconnect(self):
        BOARD.status_task.cancel()
        if BOARD.stream_task:
            BOARD.stream_task.cancel()
            BOARD.stream_task = None
        BOARD.notify.clear()

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, *exc):
        await self.disconnect()

    async def start_notify(self, uuid, cb):
        BOARD.notify[uuid] = cb

    async def stop_notify(self, uuid):
        BOARD.notify.pop(uuid, None)

    async def write_gatt_char(self, uuid, data, response=False):
        assert uuid == blt.CONTROL_UUID
        await asyncio.sleep(0.001)
        await BOARD.write(bytes(data))


class FakeScanner:
    @staticmethod
    async def discover(timeout=5.0, return_adv=True):
        dev = types.SimpleNamespace(name="OpenGUT-1A2B", address="AA:BB")
        adv = types.SimpleNamespace(local_name="OpenGUT-1A2B", rssi=-48)
        return {"AA:BB": (dev, adv)}


class FakeInputStream:
    """sounddevice.InputStream: 10 ms blocks with a click every CLICK_EVERY s."""

    def __init__(self, samplerate, channels, dtype, latency, callback):
        self.rate = samplerate
        self.cb = callback
        self.latency = 0.012
        self.stop = threading.Event()

    def __enter__(self):
        t0 = time.perf_counter() + 1.0
        TRUTH["clicks"] = [t0 + k * CLICK_EVERY for k in range(40)]

        def run():
            n = int(self.rate * 0.01)
            first = time.perf_counter()
            k = 0
            while not self.stop.is_set():
                t_first = first + k * 0.01
                ready = t_first + 0.01 + self.latency
                time.sleep(max(0.0, ready - time.perf_counter()))
                block = (np.random.randn(n, 1) * 0.001).astype(np.float32)
                for tc in TRUTH["clicks"]:
                    i = int(round((tc - t_first) * self.rate))
                    if 0 <= i < n:
                        block[i:i + 30, 0] += 0.8
                ti = types.SimpleNamespace(inputBufferAdcTime=0.0, currentTime=0.0)
                self.cb(block, n, ti, None)
                k += 1

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def run(cmd, **kw):
    ns = argparse.Namespace(name=None, label="sim", **kw)
    handler = getattr(blt, "cmd_" + cmd)
    asyncio.run(handler(ns))


def main():
    tmp = Path(tempfile.mkdtemp())
    blt.RESULTS_DIR = tmp
    blt.BleakClient = FakeClient
    blt.BleakScanner = FakeScanner
    sys.modules["sounddevice"] = types.SimpleNamespace(InputStream=FakeInputStream)

    run("ping", count=60, interval=0.01, size=4, timeout=1.0, with_response=False)
    run("stream", seconds=60, wav=True)
    run("download", file=None, save=True, max_mb=10.0)
    run("latency", seconds=12, channel="ambient")
    print("RESULTS", tmp)

    # ground truth for the latency test
    import csv
    rows = list(csv.DictReader(open(next(tmp.glob("*_latency_sim")) / "clicks.csv")))
    for r in rows:
        tm = float(r["pc_mic_click_s"])
        tc = min(TRUTH["clicks"], key=lambda c: abs(c - tm))
        true_lat = TRUTH["click_arrivals"].get(tc, float("nan")) - tc
        print(f"click: mic time error {(tm - tc) * 1000:6.2f} ms, "
              f"measured {float(r['latency_ms']):6.1f} ms, true {true_lat * 1000:6.1f} ms")


if __name__ == "__main__":
    main()
