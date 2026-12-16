"""Measure the OpenGUT Bluetooth link from a PC: latency, throughput, loss.

    python ble_link_test.py list
    python ble_link_test.py ping     [--name OpenGUT-1A2B] [--count 500]
    python ble_link_test.py stream   [--name ...] [--seconds 120] [--wav]
    python ble_link_test.py download [--name ...] [--file REC/rec0001.wav] [--save]
    python ble_link_test.py latency  [--name ...] [--seconds 30]

Add --label "pc 2m worn" to name the test condition. Every run writes a
folder in results/ (CSV of every packet + summary.json) and one line in
results/summary_<test>.csv, so runs can be compared later.

ping      Round trip of a tiny command (opcode 0x41, firmware with the echo
          command). Half of it is the one-way Bluetooth + stack latency.
stream    The 4 kHz stereo live stream for N seconds: throughput, lost frames
          (from the 32-bit frame index), the board's sent/dropped counters,
          and jitter: how much later than the best packets each packet
          arrives (clock drift removed), from the moment the board could send
          it (link) and from when its audio was captured (age, which also
          holds the board's 100 ms block buffering).
download  Downloads one SD file as fast as the link allows: real throughput.
          The board must be idle (no mode running).
latency   End to end: clap or tap near the board AND the PC microphone every
          ~2 s. The time from the click in the PC mic to the packet holding
          the same click from the board is the full latency (needs numpy and
          sounddevice).

These numbers describe the link to THIS PC. Phones choose their own
connection settings (Android ~7.5-15 ms, iPhone 15-30 ms), so repeat the
important tests from the app or with a phone Bluetooth log.
"""

import argparse
import asyncio
import contextlib
import csv
import json
import math
import os
import struct
import sys
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner

NAME_PREFIX = "OpenGUT-"


def opengut_uuid(short: int) -> str:
    return f"4f47{short:04x}-7e2b-4c5e-9b3a-2d6f70656e47"


AUDIO_UUID = opengut_uuid(0x0002)
CONTROL_UUID = opengut_uuid(0x0003)
STATUS_UUID = opengut_uuid(0x0004)
RESPONSE_UUID = opengut_uuid(0x0005)

OP_STREAM_START = 0x01
OP_STREAM_STOP = 0x02
OP_LIST_FILES = 0x20
OP_READ_FILE = 0x22
OP_CANCEL_FILE = 0x23
OP_ECHO = 0x41

RESULT_OK = 0
RESULT_ENTRY = 1

STREAM_RATE = 4000          # Hz, PDM_STREAM_SAMPLE_RATE
STREAM_CHANNELS = 2         # left = ambient mic, right = body mic
FRAME_BYTES = 2 * STREAM_CHANNELS
STREAM_NEEDED_KBPS = STREAM_RATE * FRAME_BYTES * 8 / 1000  # 128 kbps of audio
# The board captures audio in 100 ms PDM blocks (PDM_BLOCKS_PER_SECOND 10) and
# sends a block's packets together once the block is complete: 400 stream
# frames per block, counted from the start of the stream.
STREAM_BLOCK_FRAMES = STREAM_RATE // 10

RESULTS_DIR = Path(__file__).resolve().parent / "results"


class TestError(Exception):
    """A test cannot go on; main() prints the message (no traceback)."""

ERRNO_NAMES = {-16: "EBUSY (a mode is running)", -2: "ENOENT (no such file)",
               -13: "EACCES (notifications off)", -22: "EINVAL", -128: "not supported by this firmware"}


# ---------------------------------------------------------------------------
# Statistics (pure functions, no Bluetooth)
# ---------------------------------------------------------------------------

def percentile(values, p):
    """p in 0..100, linear interpolation like numpy's default."""
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo = math.floor(k)
    hi = math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def describe_ms(values_s):
    """min / median / mean / p95 / p99 / max of seconds, returned in ms."""
    if not values_s:
        return {}
    ms = [v * 1000.0 for v in values_s]
    return {
        "min_ms": round(min(ms), 2),
        "median_ms": round(percentile(ms, 50), 2),
        "mean_ms": round(sum(ms) / len(ms), 2),
        "p95_ms": round(percentile(ms, 95), 2),
        "p99_ms": round(percentile(ms, 99), 2),
        "max_ms": round(max(ms), 2),
    }


def linear_fit(xs, ys):
    """Least-squares y = a + b*x."""
    n = len(xs)
    if n < 2:
        return (ys[0] if ys else 0.0), 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return my, 0.0
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


@dataclass
class Packet:
    arrival: float      # PC time (perf_counter, s)
    first_frame: int    # board frame index of the first frame
    frames: int
    size: int           # bytes on the air (ATT payload)


def detrended_spread(times, delays, window_s=5.0):
    """Delay of each item above the earliest ones, with the clock drift removed.

    The board and the PC have different clocks, so absolute delays are
    unknown. The lowest delay in each window is fitted with a straight line
    (the drift), and each delay is measured against it: 0 = as early as the
    best items. Returns (spread list in s, drift in ppm)."""
    t0 = times[0]
    xs, ys = [], []
    start = 0
    n = len(times)
    while start < n:
        end = start
        while end < n and times[end] - times[start] < window_s:
            end += 1
        i = min(range(start, end), key=lambda k: delays[k])
        xs.append(times[i] - t0)
        ys.append(delays[i])
        start = end
    a, b = linear_fit(xs, ys)
    residual = [d - (a + b * (t - t0)) for t, d in zip(times, delays)]
    base = min(residual)
    return [r - base for r in residual], b * 1e6


def analyse_stream(packets, window_s=5.0):
    """Loss, throughput and timing of a live stream.

    link_delay_spread: how much later than the best packets each packet
      arrives, measured from the moment the board could send it (its 100 ms
      block complete). This is the radio + Bluetooth stack + PC part.
    audio_age_spread: the same from the moment the packet's last frame was
      captured, so it also contains the 100 ms block buffering on the board.
    """
    if len(packets) < 2:
        return {"packets": len(packets)}

    by_frame = sorted(packets, key=lambda p: p.first_frame)
    lost = 0
    repeated = 0
    gaps = []
    expected = by_frame[0].first_frame
    for p in by_frame:
        if p.first_frame > expected:
            gaps.append(p.first_frame - expected)
            lost += p.first_frame - expected
        elif p.first_frame < expected:
            repeated += 1
        expected = max(expected, p.first_frame + p.frames)
    out_of_order = sum(1 for a, b in zip(packets, packets[1:]) if b.first_frame < a.first_frame)

    span_frames = expected - by_frame[0].first_frame
    received_frames = sum(p.frames for p in packets)
    duration = packets[-1].arrival - packets[0].arrival
    total_bytes = sum(p.size for p in packets)
    inter = [b.arrival - a.arrival for a, b in zip(packets, packets[1:])]

    times = [p.arrival for p in packets]
    captured = [(p.first_frame + p.frames) / STREAM_RATE for p in packets]
    released = [math.ceil((p.first_frame + p.frames) / STREAM_BLOCK_FRAMES) * STREAM_BLOCK_FRAMES / STREAM_RATE
                for p in packets]
    link_spread, drift = detrended_spread(times, [t - r for t, r in zip(times, released)], window_s)
    age_spread, _ = detrended_spread(times, [t - c for t, c in zip(times, captured)], window_s)

    return {
        "packets": len(packets),
        "duration_s": round(duration, 2),
        "frames_received": received_frames,
        "frames_expected": span_frames,
        "frames_lost": lost,
        "loss_percent": round(100.0 * lost / span_frames, 3) if span_frames else 0.0,
        "gaps": len(gaps),
        "longest_gap_ms": round(max(gaps, default=0) * 1000.0 / STREAM_RATE, 1),
        "repeated_packets": repeated,
        "out_of_order_packets": out_of_order,
        "throughput_kbps": round(total_bytes * 8 / duration / 1000.0, 1) if duration > 0 else 0.0,
        "audio_kbps_needed": STREAM_NEEDED_KBPS,
        "frames_per_packet_max": max(p.frames for p in packets),
        "inter_arrival": describe_ms(inter),
        "link_delay_spread": describe_ms(link_spread),
        "audio_age_spread": describe_ms(age_spread),
        "clock_drift_ppm": round(drift, 1),
    }


def analyse_ping(rows):
    """rows: dicts with rtt (s) or None for a timeout."""
    rtts = [r["rtt"] for r in rows if r["rtt"] is not None]
    timeouts = sum(1 for r in rows if r["rtt"] is None)
    out = {"sent": len(rows), "replies": len(rtts), "timeouts": timeouts,
           "round_trip": describe_ms(rtts)}
    if rtts:
        out["one_way_estimate_median_ms"] = round(percentile(rtts, 50) * 500.0, 2)
    return out


def find_onsets(samples, rate, smooth_ms=2.0, refractory_s=0.6, factor=8.0):
    """Sample indexes where a click starts: the envelope of the sample-to-sample
    difference (a crude high-pass) jumps above `factor` x its median."""
    import numpy as np

    x = np.asarray(samples, dtype=np.float64)
    if x.size < 10:
        return []
    diff = np.abs(np.diff(x, prepend=x[0]))
    win = max(1, int(rate * smooth_ms / 1000.0))
    env = np.convolve(diff, np.ones(win) / win, mode="same")
    noise = np.median(env) + 1e-9
    threshold = noise * factor
    above = env > threshold
    onsets = []
    last = -10 ** 12
    refractory = int(refractory_s * rate)
    for i in np.flatnonzero(above):
        if i - last >= refractory:
            onsets.append(int(i))
            last = i
    return onsets


def pair_clicks(mic_times, stream_times, max_latency_s=1.5, min_latency_s=-0.05):
    """Matches each PC-mic click with the first board click that arrives
    after it (within max_latency_s). Returns (mic_time, stream_time, latency)."""
    pairs = []
    used = set()
    for tm in mic_times:
        best = None
        for j, ts in enumerate(stream_times):
            if j in used:
                continue
            lat = ts - tm
            if min_latency_s <= lat <= max_latency_s and (best is None or lat < best[1]):
                best = (j, lat)
        if best is not None:
            used.add(best[0])
            pairs.append((tm, stream_times[best[0]], best[1]))
    return pairs


# ---------------------------------------------------------------------------
# Bluetooth helpers
# ---------------------------------------------------------------------------

async def find_boards(name=None, timeout=6.0):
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


async def pick_board(name):
    boards = await find_boards(name)
    if not boards:
        raise TestError(f"No board found{' named ' + name if name else ''}. "
                 "Is it on, advertising, and not connected to the app?")
    if len(boards) > 1 and not name:
        raise TestError("Several boards found (" + ", ".join(b[0] for b in boards) + "): pick one with --name")
    print(f"Using {boards[0][0]} ({boards[0][1]}, {boards[0][2]} dBm)")
    return boards[0]


CONNECT_HELP = ("Could not connect to {name}. Try: wait 30 s; turn the PC's Bluetooth off and on "
                "(Windows can keep an old connection open, e.g. after Ctrl+C); close the phone app; "
                "if Windows paired with the board, remove it in Settings > Bluetooth & devices.")


@contextlib.asynccontextmanager
async def connect_board(board, attempts=2, timeout=20.0):
    """BleakClient for the board, with one retry and a clear message on failure."""
    last = None
    for attempt in range(1, attempts + 1):
        client = BleakClient(board[1], timeout=timeout)
        try:
            await client.connect()
        except Exception as e:  # noqa: BLE001 - bleak raises timeouts, OSError, BleakError...
            last = e
            if attempt < attempts:
                print(f"  connection attempt {attempt} failed ({type(e).__name__}), retrying...")
                await asyncio.sleep(2.0)
            continue
        try:
            yield client
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()
        return
    raise TestError(CONNECT_HELP.format(name=board[0]) + f" [{type(last).__name__}: {last}]")


def parse_status(data: bytes):
    if len(data) < 16:
        return None
    version, flags, mode, channels, rate, capture, sent, dropped = struct.unpack_from("<BBBBHHII", data)
    return {"version": version, "flags": flags, "mode": mode, "stream_channels": channels,
            "stream_rate": rate, "capture_rate": capture, "sent": sent, "dropped": dropped}


class Link:
    """One connection: control writes, responses matched to requests."""

    def __init__(self, client: BleakClient):
        self.client = client
        self.next_id = 1
        self.waiting = {}   # (opcode, request id) -> asyncio.Queue of (time, result, payload)
        self.status = None
        self.status_log = []

    async def start(self):
        await self.client.start_notify(RESPONSE_UUID, self._on_response)
        await self.client.start_notify(STATUS_UUID, self._on_status)

    def _on_response(self, _char, data: bytearray):
        t = time.perf_counter()
        if len(data) < 3:
            return
        key = (data[0], data[1])
        q = self.waiting.get(key)
        if q is not None:
            q.put_nowait((t, struct.unpack_from("<b", data, 2)[0], bytes(data[3:])))

    def _on_status(self, _char, data: bytearray):
        st = parse_status(bytes(data))
        if st is not None:
            st["time"] = time.perf_counter()
            self.status = st
            self.status_log.append(st)

    def new_request(self, opcode):
        rid = self.next_id
        self.next_id = 1 if self.next_id >= 255 else self.next_id + 1
        q = asyncio.Queue()
        self.waiting[(opcode, rid)] = q
        return rid, q

    def done(self, opcode, rid):
        self.waiting.pop((opcode, rid), None)

    async def send(self, opcode, rid, args=b"", response=False):
        await self.client.write_gatt_char(CONTROL_UUID, bytes([opcode, rid]) + args, response=response)

    async def command(self, opcode, args=b"", timeout=5.0):
        """Single-reply command: returns (result, payload)."""
        rid, q = self.new_request(opcode)
        try:
            await self.send(opcode, rid, args, response=True)
            _, result, payload = await asyncio.wait_for(q.get(), timeout)
            return result, payload
        finally:
            self.done(opcode, rid)


def mtu_of(client):
    try:
        return int(client.mtu_size)
    except Exception:  # noqa: BLE001 - not every backend reports it
        return None


def result_text(result):
    return ERRNO_NAMES.get(result, f"error {result}")


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

class Run:
    def __init__(self, test, args, board):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        label = "".join(c if c.isalnum() or c in "-_" else "_" for c in (args.label or ""))
        self.dir = RESULTS_DIR / f"{stamp}_{test}{'_' + label if label else ''}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.summary = {"test": test, "time": datetime.now().isoformat(timespec="seconds"),
                        "board": board[0], "rssi_dbm": board[2], "label": args.label or ""}

    def write_csv(self, name, header, rows):
        with open(self.dir / name, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)

    def finish(self, headline):
        (self.dir / "summary.json").write_text(json.dumps(self.summary, indent=2))
        line = {"time": self.summary["time"], "test": self.summary["test"],
                "board": self.summary["board"], "label": self.summary["label"],
                "rssi_dbm": self.summary["rssi_dbm"], "mtu": self.summary.get("mtu"), **headline}
        # one table per test type, so every row has the same columns
        table = RESULTS_DIR / f"summary_{self.summary['test']}.csv"
        new = not table.exists()
        with open(table, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(list(line.keys()))
            w.writerow(list(line.values()))
        print(json.dumps(self.summary, indent=2))
        print(f"\nSaved in {self.dir}")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def cmd_list(_args):
    boards = await find_boards()
    if not boards:
        print("No OpenGUT boards advertising.")
    for name, addr, rssi in boards:
        print(f"{name:16} {addr}  {rssi} dBm")


async def cmd_ping(args):
    board = await pick_board(args.name)
    run = Run("ping", args, board)
    async with connect_board(board) as client:
        link = Link(client)
        await link.start()
        run.summary["mtu"] = mtu_of(client)
        await asyncio.sleep(1.0)  # let the board finish its PHY / MTU updates

        pad = bytes(max(0, args.size - 4))
        rows = []
        print(f"Pinging {args.count} times...")
        for seq in range(args.count):
            rid, q = link.new_request(OP_ECHO)
            t0 = time.perf_counter()
            await link.send(OP_ECHO, rid, struct.pack("<I", seq) + pad, response=args.with_response)
            try:
                t1, result, payload = await asyncio.wait_for(q.get(), args.timeout)
            except asyncio.TimeoutError:
                rows.append({"seq": seq, "sent": t0, "rtt": None, "board_us": None})
            else:
                if result < 0:
                    raise TestError(f"Board answered {result_text(result)}: flash the firmware with the "
                             "echo command (0x41) first.")
                board_us = struct.unpack_from("<Q", payload, len(payload) - 8)[0] if len(payload) >= 12 else None
                rows.append({"seq": seq, "sent": t0, "rtt": t1 - t0, "board_us": board_us})
            finally:
                link.done(OP_ECHO, rid)
            if (seq + 1) % 100 == 0:
                print(f"  {seq + 1}/{args.count}")
            await asyncio.sleep(args.interval)

    run.write_csv("ping.csv", ["seq", "sent_s", "rtt_ms", "board_uptime_us"],
                  [[r["seq"], f"{r['sent']:.6f}", "" if r["rtt"] is None else f"{r['rtt'] * 1000:.3f}",
                    r["board_us"] or ""] for r in rows])
    res = analyse_ping(rows)
    run.summary.update({"payload_bytes": max(4, args.size), "write_with_response": args.with_response, **res})
    rt = res.get("round_trip", {})
    run.finish({"rtt_median_ms": rt.get("median_ms"), "rtt_p95_ms": rt.get("p95_ms"),
                "rtt_max_ms": rt.get("max_ms"), "timeouts": res["timeouts"]})


async def run_stream(link, seconds, on_packet=None):
    """Starts the live stream, collects packets for `seconds`, stops it."""
    packets = []

    def on_audio(_char, data: bytearray):
        t = time.perf_counter()
        if len(data) < 4 + FRAME_BYTES:
            return
        first = struct.unpack_from("<I", data)[0]
        frames = (len(data) - 4) // FRAME_BYTES
        packets.append(Packet(t, first, frames, len(data)))
        if on_packet is not None:
            on_packet(t, first, bytes(data[4:4 + frames * FRAME_BYTES]))

    await link.client.start_notify(AUDIO_UUID, on_audio)
    result, _ = await link.command(OP_STREAM_START)
    if result < 0:
        raise TestError(f"Stream start refused: {result_text(result)}")
    start_status = link.status
    print(f"Streaming for {seconds:g} s...")
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        await asyncio.sleep(min(5.0, max(0.1, end - time.perf_counter())))
        lost = analyse_stream(packets).get("frames_lost", 0) if len(packets) > 1 else 0
        print(f"  {len(packets)} packets, {lost} frames lost")
    # Board counters as they were during the test: once the stream stops and
    # notifications are turned off, packets still queued on the board count as
    # "dropped", which is not a link problem.
    during_status = link.status
    try:
        await link.command(OP_STREAM_STOP)
    except asyncio.TimeoutError:
        pass
    await asyncio.sleep(0.5)    # let queued packets arrive before notifications stop
    await link.client.stop_notify(AUDIO_UUID)
    return packets, start_status, during_status


def board_counters(start, end):
    if not start or not end:
        return {}
    sent = end["sent"]
    dropped = end["dropped"]
    total = sent + dropped
    return {"board_sent_packets": sent, "board_dropped_packets": dropped,
            "board_drop_percent": round(100.0 * dropped / total, 3) if total else 0.0,
            "board_recording": bool(end["flags"] & 0x02)}


async def cmd_stream(args):
    board = await pick_board(args.name)
    run = Run("stream", args, board)
    audio = []
    async with connect_board(board) as client:
        link = Link(client)
        await link.start()
        run.summary["mtu"] = mtu_of(client)
        await asyncio.sleep(1.0)
        packets, st0, st1 = await run_stream(
            link, args.seconds, (lambda t, f, pcm: audio.append((f, pcm))) if args.wav else None)

    run.write_csv("packets.csv", ["arrival_s", "first_frame", "frames", "bytes"],
                  [[f"{p.arrival:.6f}", p.first_frame, p.frames, p.size] for p in packets])
    run.write_csv("status.csv", ["time_s", "flags", "sent", "dropped"],
                  [[f"{s['time']:.3f}", s["flags"], s["sent"], s["dropped"]] for s in link.status_log])
    if args.wav and audio:
        write_stream_wav(run.dir / "stream.wav", audio)
    res = analyse_stream(packets)
    run.summary.update(res)
    run.summary.update(board_counters(st0, st1))
    jit = res.get("link_delay_spread", {})
    run.finish({"throughput_kbps": res.get("throughput_kbps"), "loss_percent": res.get("loss_percent"),
                "link_jitter_p95_ms": jit.get("p95_ms"), "link_jitter_max_ms": jit.get("max_ms"),
                "board_dropped": run.summary.get("board_dropped_packets")})


def write_stream_wav(path, audio):
    """Received audio as a 4 kHz stereo WAV, with silence where frames were lost."""
    audio.sort(key=lambda a: a[0])
    first = audio[0][0]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(STREAM_CHANNELS)
        w.setsampwidth(2)
        w.setframerate(STREAM_RATE)
        pos = first
        for frame, pcm in audio:
            if frame > pos:
                w.writeframes(bytes((frame - pos) * FRAME_BYTES))
                pos = frame
            if frame == pos:
                w.writeframes(pcm)
                pos += len(pcm) // FRAME_BYTES


async def list_files(link):
    rid, q = link.new_request(OP_LIST_FILES)
    files = []
    try:
        await link.send(OP_LIST_FILES, rid, response=True)
        while True:
            _, result, payload = await asyncio.wait_for(q.get(), 10.0)
            if result == RESULT_ENTRY and len(payload) >= 6:
                _, size = struct.unpack_from("<HI", payload)
                files.append((payload[6:].decode("utf-8", "replace"), size))
            elif result == RESULT_OK:
                return files
            else:
                raise TestError(f"File list failed: {result_text(result)}")
    finally:
        link.done(OP_LIST_FILES, rid)


async def cmd_download(args):
    board = await pick_board(args.name)
    run = Run("download", args, board)
    async with connect_board(board) as client:
        link = Link(client)
        await link.start()
        run.summary["mtu"] = mtu_of(client)
        await asyncio.sleep(1.0)

        files = await list_files(link)
        if not files:
            raise TestError("No WAV files on the card.")
        if args.file:
            match = [f for f in files if f[0].lower() == args.file.lower()]
            if not match:
                raise TestError(f"{args.file} not on the card. Files: " + ", ".join(f[0] for f in files[:20]))
            name, size = match[0]
        else:
            # Default: the largest file up to --max-mb (a long recording can be
            # hundreds of MB and take an hour), else the smallest one.
            limit = args.max_mb * 1e6
            small = [f for f in files if 0 < f[1] <= limit]
            name, size = max(small, key=lambda f: f[1]) if small else min(files, key=lambda f: f[1])
        print(f"Downloading {name} ({size / 1e6:.2f} MB) to measure throughput"
              f"{'' if args.save else ' (not saved)'}...")

        rid, q = link.new_request(OP_READ_FILE)
        chunks = []          # (time, offset, length)
        data = bytearray() if args.save else None
        t_request = time.perf_counter()
        await link.send(OP_READ_FILE, rid, struct.pack("<I", 0) + name.encode(), response=True)
        next_print = t_request + 2.0
        received = 0
        try:
            while True:
                t, result, payload = await asyncio.wait_for(q.get(), 10.0)
                if result == RESULT_ENTRY:
                    offset = struct.unpack_from("<I", payload)[0]
                    body = payload[4:]
                    chunks.append((t, offset, len(body)))
                    received += len(body)
                    if data is not None:
                        data[offset:offset + len(body)] = body
                    if t >= next_print:
                        rate = received * 8 / (t - t_request) / 1000
                        print(f"  {received / 1e6:.2f} / {size / 1e6:.2f} MB  ({rate:.0f} kbps)")
                        next_print = t + 2.0
                elif result == RESULT_OK:
                    t_end = t
                    break
                else:
                    raise TestError(f"Download failed: {result_text(result)}")
        except (asyncio.TimeoutError, KeyboardInterrupt):
            await link.send(OP_CANCEL_FILE, 0)
            raise TestError("Download stalled (no data for 10 s); cancelled.")
        finally:
            link.done(OP_READ_FILE, rid)

    if data is not None:
        (run.dir / Path(name).name).write_bytes(bytes(data))

    contiguous = all(b[1] == a[1] + a[2] for a, b in zip(chunks, chunks[1:]))
    t_first = chunks[0][0] if chunks else t_end
    inter = [b[0] - a[0] for a, b in zip(chunks, chunks[1:])]
    run.write_csv("chunks.csv", ["time_s", "offset", "bytes"], [[f"{c[0]:.6f}", c[1], c[2]] for c in chunks])
    total_s = t_end - t_request
    steady_s = t_end - t_first
    res = {
        "file": name, "file_bytes": size, "bytes_received": received,
        "complete": received == size and contiguous,
        "time_to_first_data_ms": round((t_first - t_request) * 1000, 1),
        "total_s": round(total_s, 2),
        "throughput_kbps": round(received * 8 / total_s / 1000, 1) if total_s > 0 else 0,
        "throughput_steady_kbps": round(received * 8 / steady_s / 1000, 1) if steady_s > 0 else 0,
        "bytes_per_notification": max((c[2] for c in chunks), default=0),
        "longest_pause_ms": round(max(inter, default=0) * 1000, 1),
    }
    run.summary.update(res)
    run.finish({"throughput_kbps": res["throughput_kbps"], "throughput_steady_kbps": res["throughput_steady_kbps"],
                "longest_pause_ms": res["longest_pause_ms"], "complete": res["complete"]})


MIC_RATE = 48000


def record_mic(out_path, max_seconds, ready, failed, stop):
    """Records the PC's default microphone until `stop` is set (or max_seconds)
    and saves the samples with their PC capture times to `out_path` (.npz).

    On Windows this runs in its own process: sounddevice sets up COM in a way
    that stops bleak's Bluetooth callbacks, so the two must not share a process.
    time.perf_counter() is the same system clock in both processes."""
    import numpy as np

    blocks = []  # (PC time of the callback, age of the first sample or nan, samples)
    error = ""
    latency = 0.0
    try:
        import sounddevice as sd

        def on_mic(indata, frames, time_info, _status):
            now = time.perf_counter()
            age = float("nan")
            try:
                if time_info.inputBufferAdcTime and time_info.currentTime:
                    a = time_info.currentTime - time_info.inputBufferAdcTime
                    if 0 < a < 1.0:
                        age = a
            except AttributeError:
                pass
            blocks.append((now, age, indata[:, 0].copy()))

        with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="float32", latency="low",
                            callback=on_mic) as stream:
            latency = float(stream.latency)
            ready.set()
            stop.wait(max_seconds)
    except Exception as e:  # noqa: BLE001 - report any microphone problem to the main process
        error = f"{type(e).__name__}: {e}"
    np.savez(out_path,
             now=np.array([b[0] for b in blocks], dtype=np.float64),
             age=np.array([b[1] for b in blocks], dtype=np.float64),
             lengths=np.array([len(b[2]) for b in blocks], dtype=np.int64),
             samples=(np.concatenate([b[2] for b in blocks]) if blocks else np.zeros(0, np.float32)),
             latency=np.float64(latency), error=np.array(error))
    if error:
        failed.set()  # after the file is saved, so finish() can read the reason


class MicRecorder:
    """record_mic() in a separate process on Windows, in a thread elsewhere."""

    def __init__(self, out_path, max_seconds):
        self.path = Path(out_path)
        if sys.platform == "win32" or os.environ.get("BLE_TEST_MIC_PROCESS"):
            import multiprocessing as mp
            self.ready, self.failed, self.stop_event = mp.Event(), mp.Event(), mp.Event()
            self.worker = mp.Process(target=record_mic, daemon=True,
                                     args=(str(self.path), max_seconds, self.ready, self.failed,
                                           self.stop_event))
        else:
            import threading
            self.ready, self.failed, self.stop_event = threading.Event(), threading.Event(), threading.Event()
            self.worker = threading.Thread(target=record_mic, daemon=True,
                                           args=(str(self.path), max_seconds, self.ready, self.failed,
                                                 self.stop_event))
        self.worker.start()

    async def wait_ready(self, timeout=20.0):
        """Returns once the microphone records; raises with the reason if it cannot."""
        end = time.perf_counter() + timeout
        while not self.ready.is_set():
            if self.failed.is_set() or not self.worker.is_alive():
                self.finish()  # raises with the reason
                raise TestError("The PC microphone stopped unexpectedly.")
            if time.perf_counter() > end:
                raise TestError("The PC microphone did not start (check Windows' default input device).")
            await asyncio.sleep(0.05)

    def finish(self):
        import numpy as np

        if getattr(self, "data", None) is not None:
            return self.data
        self.stop_event.set()
        self.worker.join(15.0)
        if not self.path.exists():
            raise TestError("The microphone recording was not saved.")
        data = self.data = dict(np.load(self.path))
        if str(data["error"]):
            raise TestError(f"PC microphone failed: {data['error']}. Check Windows' default input "
                            "device and that numpy and sounddevice are installed.")
        return data


async def cmd_latency(args):
    try:
        import numpy as np
    except ImportError as e:
        raise TestError(f"The latency test needs numpy and sounddevice ({e}). "
                        "Run: pip install numpy sounddevice")

    board = await pick_board(args.name)
    run = Run("latency", args, board)
    stream_pcm = []      # (first frame, pcm bytes, arrival)
    async with connect_board(board) as client:
        link = Link(client)
        await link.start()
        run.summary["mtu"] = mtu_of(client)
        await asyncio.sleep(1.0)
        recorder = MicRecorder(run.dir / "pc_mic.npz", args.seconds + 60)
        try:
            await recorder.wait_ready()
            print("Clap or tap a pen sharply next to the board AND the PC microphone,")
            print("once every ~2 seconds, until the test ends. Keep both within ~30 cm.")
            packets, _, _ = await run_stream(link, args.seconds,
                                             lambda t, f, pcm: stream_pcm.append((f, pcm, t)))
        finally:
            mic_data = recorder.finish()

    mic_rate = MIC_RATE
    lengths = mic_data["lengths"]
    if lengths.size == 0 or not stream_pcm:
        raise TestError("No audio captured.")
    now = mic_data["now"]
    age = mic_data["age"]
    starts = np.concatenate([[0], np.cumsum(lengths)])

    # PC microphone: one continuous signal; the time of its first sample is
    # taken from all blocks (the audio driver's capture times when it gives
    # them, else the earliest callback minus the reported input latency).
    has_age = ~np.isnan(age)
    if has_age.sum() > len(lengths) // 2:
        mic_t0 = float(np.median((now - age - starts[:-1] / mic_rate)[has_age]))
        run.summary["pc_mic_timing"] = "driver capture times"
    else:
        mic_t0 = float(np.min(now - starts[1:] / mic_rate)) - float(mic_data["latency"])
        run.summary["pc_mic_timing"] = "callback times - reported input latency"
    mic = mic_data["samples"]
    mic_onsets = find_onsets(mic, mic_rate)
    mic_times = [mic_t0 + i / mic_rate for i in mic_onsets]

    # Board stream: samples of the chosen mic, and the arrival time of each frame's packet
    ch = 0 if args.channel == "ambient" else 1
    stream_pcm.sort(key=lambda s: s[0])
    first = stream_pcm[0][0]
    total = stream_pcm[-1][0] + len(stream_pcm[-1][1]) // FRAME_BYTES - first
    board_sig = np.zeros(total, dtype=np.int16)
    arrival = np.full(total, np.nan)
    for frame, pcm, t in stream_pcm:
        samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, STREAM_CHANNELS)[:, ch]
        board_sig[frame - first:frame - first + len(samples)] = samples
        arrival[frame - first:frame - first + len(samples)] = t
    stream_onsets = [i for i in find_onsets(board_sig, STREAM_RATE) if not math.isnan(arrival[i])]
    stream_times = [float(arrival[i]) for i in stream_onsets]

    pairs = pair_clicks(mic_times, stream_times)
    run.write_csv("clicks.csv", ["pc_mic_click_s", "board_click_arrival_s", "latency_ms"],
                  [[f"{a:.6f}", f"{b:.6f}", f"{c * 1000:.1f}"] for a, b, c in pairs])
    lat = [p[2] for p in pairs]
    res = {"clicks_pc_mic": len(mic_times), "clicks_board": len(stream_times), "clicks_matched": len(pairs),
           "pc_mic_reported_latency_ms": round(float(mic_data["latency"]) * 1000, 1),
           "end_to_end": describe_ms(lat), "channel": args.channel,
           "stream_loss_percent": analyse_stream(packets).get("loss_percent")}
    run.summary.update(res)
    if len(pairs) < 3:
        print("Few clicks matched: clap louder / closer, or check the PC microphone is the default input.")
    e2e = res["end_to_end"]
    run.finish({"e2e_median_ms": e2e.get("median_ms"), "e2e_min_ms": e2e.get("min_ms"),
                "e2e_max_ms": e2e.get("max_ms"), "clicks_matched": len(pairs)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="find OpenGUT boards")

    def common(p):
        p.add_argument("--name", help="board name, e.g. OpenGUT-1A2B")
        p.add_argument("--label", help='test condition, e.g. "pc 2m worn"')

    p = sub.add_parser("ping", help="round-trip latency of a tiny command")
    common(p)
    p.add_argument("--count", type=int, default=500)
    p.add_argument("--interval", type=float, default=0.05, help="seconds between pings")
    p.add_argument("--size", type=int, default=4, help="payload bytes (min 4)")
    p.add_argument("--timeout", type=float, default=2.0)
    p.add_argument("--with-response", action="store_true", help="ATT write with response")

    p = sub.add_parser("stream", help="live stream: throughput, loss, jitter")
    common(p)
    p.add_argument("--seconds", type=float, default=120)
    p.add_argument("--wav", action="store_true", help="also save the received audio")

    p = sub.add_parser("download", help="file download throughput")
    common(p)
    p.add_argument("--file", help="name as listed, e.g. REC/rec0001.wav")
    p.add_argument("--max-mb", type=float, default=10.0,
                   help="without --file: the largest file up to this size (default 10 MB)")
    p.add_argument("--save", action="store_true", help="also save the downloaded file")

    p = sub.add_parser("latency", help="end-to-end audio latency with claps")
    common(p)
    p.add_argument("--seconds", type=float, default=30)
    p.add_argument("--channel", choices=["ambient", "body"], default="ambient")

    args = ap.parse_args()
    handlers = {"list": cmd_list, "ping": cmd_ping, "stream": cmd_stream,
                "download": cmd_download, "latency": cmd_latency}
    try:
        asyncio.run(handlers[args.cmd](args))
    except TestError as e:
        print(f"Error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
