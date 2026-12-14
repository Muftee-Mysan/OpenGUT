"""OpenGUT IMU viewer: live BHI360 data over BLE from an OpenGUT board (firmware 1.2.0+).

    python imu_viewer.py                          # GUI
    python imu_viewer.py --headless -s 10         # stream 10 s, print stats and features
    python imu_viewer.py --headless -s 30 --csv run1.csv
    python imu_viewer.py --test still             # 10 s still check (device lying flat)
    python imu_viewer.py --test selftest          # BHI360 self-test
    python imu_viewer.py --test calibrate         # skin side down, level: axes, offsets, gyro, save
    python imu_viewer.py --test soak -s 600       # long streaming run, counts losses

GUI: time plots on fixed scales (accelerometer, gyroscope, linear acceleration),
Welch spectra, gravity vector, a feature table, motion/accuracy event log, and a
calibration panel (self-test, axis remap, offsets, save, six-position and
rotation checks). Check reports are saved as JSON in ./reports.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import queue
import sys
import threading
import time
from collections import deque

import numpy as np

import imu_checks as checks
import imu_features as feat
import imu_protocol as proto

CHANNELS = ("ax", "ay", "az", "|a|", "gx", "gy", "gz", "|g|", "lx", "ly", "lz", "|l|")
UNITS = {"a": "g", "g": "°/s", "l": "g"}
PREFIX = {proto.KIND_ACCEL: "a", proto.KIND_GYRO: "g", proto.KIND_LINEAR_ACCEL: "l"}

# Fixed plot scales (no auto-ranging). Time plots: ± value; spectra: (low, high) in units²/Hz.
ACCEL_SCALES_G = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0)
GYRO_SCALES_DPS = (1, 2, 5, 10, 25, 50, 100, 250)
PSD_RANGE = {"a": (1e-9, 1e-1), "g": (1e-5, 1e3)}
GRAVITY_SCALE_G = 1.1
ZERO_SECONDS = 1.0
REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")

STATE_READY, STATE_STREAMING, STATE_ERROR, STATE_BUSY = 1, 2, 3, 4
OP_RUNNING = 1


# --------------------------------------------------------------------------- data model


class Ring:
    """Fixed-size ring buffer of (t, x, y, z)."""

    def __init__(self, capacity: int):
        self.data = np.zeros((capacity, 4))
        self.capacity = capacity
        self.count = 0
        self.head = 0

    def clear(self):
        self.count = 0
        self.head = 0

    def extend(self, rows: np.ndarray):
        for row in rows[-self.capacity:]:
            self.data[self.head] = row
            self.head = (self.head + 1) % self.capacity
            self.count = min(self.count + 1, self.capacity)

    def all(self) -> np.ndarray:
        if self.count == 0:
            return np.zeros((0, 4))
        idx = (self.head - self.count + np.arange(self.count)) % self.capacity
        return self.data[idx]

    def last(self, seconds: float) -> np.ndarray:
        rows = self.all()
        return rows[rows[:, 0] >= rows[-1, 0] - seconds] if len(rows) else rows

    def since(self, t0: float) -> np.ndarray:
        rows = self.all()
        return rows[rows[:, 0] >= t0]


class ImuStream:
    """Decodes packets, keeps per-sensor buffers in physical units, logs events, writes CSV."""

    def __init__(self, seconds: float = 120.0, max_rate: float = 400.0):
        capacity = int(seconds * max_rate)
        self.buffers = {k: Ring(capacity) for k in proto.XYZ_KINDS}
        self.status: proto.ImuStatus | None = None
        self.events: deque = deque(maxlen=500)
        self.event_total = 0
        self.csv_file = None
        self.csv_writer = None
        self.reset()

    def reset(self):
        for ring in self.buffers.values():
            ring.clear()
        self.last_seq = None
        self.lost_packets = 0
        self.packets = 0
        self.records = {k: 0 for k in proto.KIND_NAMES}
        self.tick_base = 0
        self.last_ticks = None
        self.t0 = None

    # timestamps: 32-bit 1/64000 s ticks shared by all sensors, unwrapped, relative to the first record
    def _seconds(self, ticks: int) -> float:
        if self.last_ticks is not None and ticks < self.last_ticks - (1 << 31):
            self.tick_base += 1 << 32
            self.last_ticks = ticks
        elif self.last_ticks is None or ticks > self.last_ticks:
            self.last_ticks = ticks
        full = ticks + self.tick_base
        if self.t0 is None:
            self.t0 = full
        return (full - self.t0) / proto.TICKS_PER_SECOND

    def now(self) -> float:
        ends = [r.all()[-1, 0] for r in self.buffers.values() if r.count]
        return max(ends, default=0.0)

    def scale(self, kind: int) -> float:
        st = self.status
        if kind == proto.KIND_GYRO:
            return (st.gyro_range_dps if st else proto.DEFAULT_GYRO_RANGE_DPS) / 32768.0
        return (st.accel_range_g if st else proto.DEFAULT_ACCEL_RANGE_G) / 32768.0

    def on_status(self, status: proto.ImuStatus):
        self.status = status

    def on_data(self, payload: bytes):
        seq, records = proto.parse_data(payload)
        if seq is None:
            return
        if self.last_seq is not None:
            gap = (seq - self.last_seq - 1) & 0xFF
            if gap and seq != 0:
                self.lost_packets += gap
        self.last_seq = seq
        self.packets += 1
        if self.csv_file is not None and self.csv_writer is None:
            self._csv_header()
        rows = {k: [] for k in proto.XYZ_KINDS}
        for kind, ticks, x, y, z in records:
            t = self._seconds(ticks)
            self.records[kind] = self.records.get(kind, 0) + 1
            if kind in rows:
                s = self.scale(kind)
                values = (x * s, y * s, z * s)
                rows[kind].append((t, *values))
            else:
                values = (x, y, z)
                self.events.append((t, kind, x, y))
                self.event_total += 1
            if self.csv_writer is not None:
                self.csv_writer.writerow([f"{t:.6f}", proto.KIND_NAMES.get(kind, kind),
                                          *(f"{v:.6g}" for v in values)])
        for kind, r in rows.items():
            if r:
                self.buffers[kind].extend(np.asarray(r))

    # CSV in long format, physical units: t_s,sensor,x,y,z
    def start_csv(self, path: str):
        self.stop_csv()
        self.csv_file = open(path, "w", newline="", encoding="utf-8")
        self.csv_writer = None  # header goes in with the first packet, once the stream settings are known

    def _csv_header(self):
        st = self.status
        if st:
            self.csv_file.write(
                f"# accel_range_g={st.accel_range_g} gyro_range_dps={st.gyro_range_dps} "
                f"rate_hz={st.accel_rate_hz:g} gravity_rate_hz={st.gravity_rate_hz:g} "
                f"axes={list(st.orientation)} calib_flags={st.calib_flags}\n")
        self.csv_file.write("# units: accel/gravity/linear_accel in g, gyro in deg/s; z = out of skin when "
                            "axes are remapped; accuracy rows: x = BHI360 sensor id, y = accuracy 0-3\n")
        self.csv_writer = csv.writer(self.csv_file)
        self.csv_writer.writerow(["t_s", "sensor", "x", "y", "z"])

    def stop_csv(self):
        if self.csv_file is not None:
            self.csv_file.close()
        self.csv_file = None
        self.csv_writer = None

    # analysis
    def window(self, kind: int, seconds: float) -> tuple[np.ndarray, float]:
        rows = self.buffers[kind].last(seconds)
        if len(rows) < 2:
            return rows, 0.0
        span = rows[-1, 0] - rows[0, 0]
        return rows, (len(rows) - 1) / span if span > 0 else 0.0

    def channels(self, seconds: float) -> dict[str, tuple[np.ndarray, np.ndarray, float]]:
        out = {}
        for kind, prefix in PREFIX.items():
            rows, fs = self.window(kind, seconds)
            t = rows[:, 0]
            for i, axis in enumerate("xyz"):
                out[f"{prefix}{axis}"] = (t, rows[:, 1 + i], fs)
            out[f"|{prefix}|"] = (t, np.linalg.norm(rows[:, 1:4], axis=1), fs)
        return out

    def features(self, seconds: float) -> dict[str, dict[str, float]]:
        return {name: feat.all_features(x, fs) for name, (t, x, fs) in self.channels(seconds).items()}

    def xyz(self, kind: int, seconds: float) -> np.ndarray:
        return self.buffers[kind].last(seconds)[:, 1:4]


# --------------------------------------------------------------------------- BLE worker


class BleWorker:
    """Runs bleak in its own thread/event loop; talks to the UI through a queue."""

    def __init__(self, events: "queue.Queue[tuple]"):
        self.events = events
        self.loop = asyncio.new_event_loop()
        self.client = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def connect(self, address: str | None = None):
        return self.submit(self._connect(address))

    def disconnect(self):
        return self.submit(self._disconnect())

    def send(self, payload: bytes):
        return self.submit(self._send(payload))

    async def _connect(self, address):
        from bleak import BleakClient, BleakScanner

        self.events.put(("log", "Scanning for OpenGUT boards..."))
        if address:
            device = await BleakScanner.find_device_by_address(address, timeout=10.0)
            candidates = [device] if device is not None else []
        else:
            # Boards advertise as OpenGUT-XXXX. Older firmware nearby has no IMU service:
            # try each board in turn, strongest signal first.
            found = await BleakScanner.discover(timeout=6.0, return_adv=True)
            candidates = [d for d, adv in found.values()
                          if (d.name or adv.local_name or "").startswith(proto.BOARD_NAME_PREFIX)]
            candidates.sort(key=lambda d: -(found[d.address][1].rssi or -127))
        client = None
        for device in candidates:
            self.events.put(("log", f"Connecting to {device.name} ({device.address})..."))
            attempt = BleakClient(device, disconnected_callback=lambda c: self.events.put(("disconnected", None)))
            try:
                await attempt.connect()
            except Exception as exc:
                self.events.put(("log", f"{device.name}: {exc}"))
                continue
            if attempt.services.get_service(proto.SERVICE_UUID) is not None:
                client = attempt
                break
            self.events.put(("log", f"{device.name} has no IMU service, skipping"))
            await attempt.disconnect()
        if client is None:
            self.events.put(("error", "No OpenGUT board with an IMU found"))
            return False
        self.client = client
        await client.start_notify(proto.STATUS_UUID, lambda _, d: self.events.put(("status", bytes(d))))
        await client.start_notify(proto.DATA_UUID, lambda _, d: self.events.put(("data", bytes(d))))
        status = await client.read_gatt_char(proto.STATUS_UUID)
        self.events.put(("status", bytes(status)))
        self.events.put(("connected", f"{device.name} ({device.address}), MTU {client.mtu_size}"))
        return True

    async def _disconnect(self):
        if self.client is not None and self.client.is_connected:
            try:
                await self.client.write_gatt_char(proto.CONTROL_UUID, bytes([proto.OP_STOP]), response=True)
            except Exception:
                pass
            await self.client.disconnect()
        self.client = None

    async def _send(self, payload: bytes):
        if self.client is None or not self.client.is_connected:
            self.events.put(("error", "Not connected"))
            return
        await self.client.write_gatt_char(proto.CONTROL_UUID, payload, response=True)


def save_report(report: checks.Report, status: proto.ImuStatus | None, folder: str | None = None) -> str:
    folder = folder or REPORT_DIR
    os.makedirs(folder, exist_ok=True)
    name = report.test.replace(" ", "_")
    path = os.path.join(folder, time.strftime(f"%Y%m%d_%H%M%S_{name}.json"))
    payload = report.to_dict()
    if status is not None:
        payload["status"] = {k: (list(v) if isinstance(v, tuple) else v) for k, v in vars(status).items()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    return path


# --------------------------------------------------------------------------- headless


class Headless:
    def __init__(self, args):
        self.args = args
        self.events: queue.Queue = queue.Queue()
        self.worker = BleWorker(self.events)
        self.stream = ImuStream()

    def pump(self, timeout: float, quiet: bool = False):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                kind, value = self.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if kind == "data":
                self.stream.on_data(value)
            elif kind == "status":
                self.stream.on_status(proto.parse_status(value))
            elif kind in ("log", "connected", "error") and not quiet:
                print(f"[{kind}] {value}")
            elif kind == "disconnected":
                print("[disconnected]")

    def run_op(self, opcode: int | bytes, op: int, timeout: float = 40.0) -> proto.ImuStatus | None:
        """Send an operation and wait until the status reports its result."""
        payload = opcode if isinstance(opcode, (bytes, bytearray)) else bytes([opcode])
        self.worker.send(payload).result(timeout=10)
        started = time.monotonic()
        seen_running = False
        while time.monotonic() - started < timeout:
            self.pump(0.5, quiet=True)
            st = self.stream.status
            if st is None or st.op != op:
                continue
            if st.op_result == OP_RUNNING or st.state == STATE_BUSY:
                seen_running = True
                continue
            if seen_running or time.monotonic() - started > 2.5:
                return st
        return self.stream.status

    def connect(self) -> bool:
        ok = self.worker.connect(self.args.address).result(timeout=40)
        self.pump(0.5)
        if not ok:
            return False
        st = self.stream.status
        print("[status]", st.summary() if st else "none")
        if st:
            print("[calib ]", st.calibration_summary())
        if st and st.state == STATE_ERROR:
            print("IMU bring-up failed on the board; see status above.")
            return False
        return True

    def start(self):
        a = self.args
        self.worker.send(proto.start_command(a.rate, a.accel_range, a.gyro_range)).result(timeout=10)
        self.pump(1.0, quiet=True)
        self.stream.reset()

    def stop(self):
        self.worker.send(bytes([proto.OP_STOP])).result(timeout=10)
        self.pump(1.5, quiet=True)

    def close(self):
        self.stream.stop_csv()
        try:
            self.worker.disconnect().result(timeout=10)
        except Exception:
            pass

    def run(self) -> int:
        if not self.connect():
            self.close()
            return 2
        try:
            if self.args.test == "selftest":
                return self.run_selftest()
            if self.args.test == "still":
                return self.run_still()
            if self.args.test == "calibrate":
                return self.run_calibrate()
            return self.run_stream()
        finally:
            self.close()

    def run_selftest(self) -> int:
        print("Self-test: keep the device still...")
        st = self.run_op(proto.OP_SELF_TEST, 1)
        print("[result]", st.op_text if st else "no status")
        if st:
            print("[calib ]", st.calibration_summary())
        return 0 if st and st.op == 1 and st.op_result == 0 else 1

    def run_still(self) -> int:
        seconds = self.args.seconds
        print(f"Still check: keep the device still for {seconds:g} s...")
        self.start()
        self.pump(seconds, quiet=True)
        self.stop()
        report = checks.still_check(self.stream.xyz(proto.KIND_ACCEL, 1e9),
                                    self.stream.xyz(proto.KIND_GYRO, 1e9),
                                    self.stream.xyz(proto.KIND_GRAVITY, 1e9))
        print(report.text())
        print("  accel mean", np.round(report.data["accel_mean_g"], 4).tolist(), "g; gyro mean",
              np.round(report.data["gyro_mean_dps"], 3).tolist(), "°/s")
        print("[saved]", save_report(report, self.stream.status))
        return 0 if report.passed else 1

    def capture_rest(self, seconds: float = 3.0) -> np.ndarray | None:
        """Stream briefly and return the mean accelerometer vector, or None if the device moved."""
        self.start()
        self.pump(seconds, quiet=True)
        self.stop()
        rows = self.stream.xyz(proto.KIND_ACCEL, seconds - 0.5)
        if not checks.capture_is_stable(rows):
            std = np.round(rows.std(axis=0), 4).tolist() if len(rows) else "no data"
            print(f"  the device moved (accel std {std} g, limit {checks.STABLE_STD_G}); keep it still and run again")
            return None
        return rows.mean(axis=0)

    @staticmethod
    def tilt_deg(v: np.ndarray, axis: np.ndarray) -> float:
        return float(np.degrees(np.arccos(np.clip(np.dot(v, axis) / np.linalg.norm(v), -1, 1))))

    def run_calibrate(self) -> int:
        """Skin side down on a level table: set axes, accel offsets, gyro calibration, save."""
        level_limit = self.args.level_limit
        print("Calibration: device skin side down on a level table, keep it still.")
        mean = self.capture_rest()
        if mean is None:
            return 1
        k = int(np.argmax(np.abs(mean)))
        up = np.zeros(3)
        up[k] = np.sign(mean[k])
        tilt = self.tilt_deg(mean, up)
        print(f"  accel at rest {np.round(mean, 4).tolist()} g; tilt from the nearest axis {tilt:.2f}°")
        if tilt > level_limit:
            print(f"  not level (limit {level_limit}°): level the device and run again")
            return 1

        st = self.stream.status
        current = np.array(st.orientation).reshape(3, 3)
        m = checks.axis_remap_from_gravity(mean, current)
        print(f"1/4 set axes: {m.flatten().tolist()}")
        st = self.run_op(proto.orientation_command(m), 6)
        print("   ", st.op_text)
        if st.op != 6 or st.op_result != 0:
            return 1
        mean = self.capture_rest()
        if mean is None:
            return 1
        tilt = self.tilt_deg(mean, np.array([0.0, 0.0, 1.0]))
        print(f"    after remap: accel {np.round(mean, 4).tolist()} g, tilt from +z {tilt:.2f}°")
        if mean[2] < 0.9 or tilt > level_limit:
            print("    +z does not point up after the remap; stopping before the offsets")
            return 1

        for step, (opcode, op, name) in enumerate(((proto.OP_ACCEL_FOC, 2, "accel offsets"),
                                                   (proto.OP_GYRO_CAL, 3, "gyro calibration"),
                                                   (proto.OP_SAVE, 4, "save")), start=2):
            print(f"{step}/4 {name}...")
            st = self.run_op(opcode, op, timeout=60)
            print("   ", st.op_text)
            if st.op != op or st.op_result != 0:
                print("    stopped; calibration not saved" if op != 4 else "    save failed")
                return 1
        print("[calib ]", st.calibration_summary())
        print(f"         accel offsets {list(st.accel_offset)}, gyro offsets {list(st.gyro_offset)}, "
              f"gyro re-trim {list(st.gyro_crt)}")
        mean = self.capture_rest()
        if mean is not None:
            print(f"    after calibration: accel {np.round(mean, 4).tolist()} g, "
                  f"|a| {np.linalg.norm(mean):.4f} g, tilt from +z "
                  f"{self.tilt_deg(mean, np.array([0.0, 0.0, 1.0])):.2f}°")
        return 0

    def run_stream(self) -> int:
        a = self.args
        if a.csv:
            self.stream.start_csv(a.csv)
        self.start()
        started = time.monotonic()
        last_print = 0.0
        every = 1.0 if a.seconds <= 60 else 10.0
        while time.monotonic() - started < a.seconds:
            self.pump(0.5, quiet=True)
            elapsed = time.monotonic() - started
            if elapsed - last_print >= every:
                last_print = elapsed
                r = self.stream.records
                print(f"  {elapsed:6.1f} s  accel {r[0]}  gyro {r[1]}  gravity {r[2]}  linear {r[3]}  "
                      f"events {r[4] + r[5]}  accuracy {r[6]}  lost packets {self.stream.lost_packets}")
        self.stop()
        st = self.stream.status
        print("[status]", st.summary() if st else "none")
        if st:
            print("[calib ]", st.calibration_summary())
        for kind in proto.XYZ_KINDS:
            rows, fs = self.stream.window(kind, a.seconds + 5)
            print(f"{proto.KIND_NAMES[kind]:13}: {len(rows):7} samples, measured rate {fs:7.2f} Hz")
        for t, kind, x, y in list(self.stream.events)[-10:]:
            extra = f" sensor {x} -> {y}/3" if kind == proto.KIND_ACCURACY else ""
            print(f"  event {t:8.3f} s  {proto.KIND_NAMES[kind]}{extra}")
        window = min(a.window, a.seconds)
        table = self.stream.features(window)
        names = feat.TIME_FEATURES + feat.FREQ_FEATURES
        print(f"\nFeatures over the last {window:g} s")
        print("channel " + " ".join(f"{n[:11]:>11}" for n in names))
        for ch in CHANNELS:
            print(f"{ch:7} " + " ".join(f"{table[ch][n]:11.4g}" for n in names))
        lost = self.stream.lost_packets + (st.records_dropped if st else 0)
        print(f"\nlost packets {self.stream.lost_packets}, dropped on board {st.records_dropped if st else '?'}")
        return 0 if lost == 0 else 1


# --------------------------------------------------------------------------- GUI


def run_gui(args):
    import pyqtgraph as pg
    from PyQt6 import QtCore, QtWidgets

    pg.setConfigOptions(antialias=True, background="w", foreground="k")
    colours = {"x": (214, 39, 40), "y": (44, 160, 44), "z": (31, 119, 180), "m": (90, 90, 90)}

    def fixed_plot(plots, row, col, title):
        p = plots.addPlot(row=row, col=col, title=title)
        p.addLegend(offset=(5, 5))
        p.showGrid(x=True, y=True, alpha=0.3)
        p.setMouseEnabled(x=False, y=True)
        p.disableAutoRange()
        p.hideButtons()
        return p

    class Window(QtWidgets.QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("OpenGUT IMU viewer")
            self.resize(1500, 1000)
            self.events: queue.Queue = queue.Queue()
            self.worker = BleWorker(self.events)
            self.stream = ImuStream()
            self.connected = False
            self.streaming = False
            self.link = ""
            self.baseline: dict[str, float] = {}
            self.pending_op: str | None = None
            self.pending_seen_busy = False
            self.resume_after_op = False
            self.events_shown = 0
            self.wizard: dict | None = None

            central = QtWidgets.QWidget()
            self.setCentralWidget(central)
            layout = QtWidgets.QVBoxLayout(central)

            # --- connection / stream row
            bar = QtWidgets.QHBoxLayout()
            self.connect_btn = QtWidgets.QPushButton("Connect")
            self.connect_btn.clicked.connect(self.toggle_connect)
            self.rate = self.combo([f"{r} Hz" for r in proto.RATES_HZ], f"{args.rate} Hz")
            self.accel_range = self.combo([f"±{r} g" for r in proto.ACCEL_RANGES_G], f"±{args.accel_range} g")
            self.gyro_range = self.combo([f"±{r} °/s" for r in proto.GYRO_RANGES_DPS], f"±{args.gyro_range} °/s")
            self.start_btn = QtWidgets.QPushButton("Start")
            self.start_btn.setEnabled(False)
            self.start_btn.clicked.connect(self.toggle_stream)
            self.window_s = QtWidgets.QDoubleSpinBox()
            self.window_s.setRange(1.0, 60.0)
            self.window_s.setValue(args.window)
            self.window_s.setSuffix(" s window")
            self.record_btn = QtWidgets.QPushButton("Record CSV")
            self.record_btn.setCheckable(True)
            self.record_btn.toggled.connect(self.toggle_record)
            self.reinit_btn = QtWidgets.QPushButton("Re-init IMU")
            self.reinit_btn.setEnabled(False)
            self.reinit_btn.clicked.connect(lambda: self.worker.send(bytes([proto.OP_REINIT])))
            for w in (self.connect_btn, QtWidgets.QLabel("Rate"), self.rate, QtWidgets.QLabel("Accel"),
                      self.accel_range, QtWidgets.QLabel("Gyro"), self.gyro_range, self.start_btn,
                      self.window_s, self.record_btn, self.reinit_btn):
                bar.addWidget(w)
            bar.addStretch(1)
            layout.addLayout(bar)

            # --- view row
            self.accel_scale = self.combo([f"±{v:g} g" for v in ACCEL_SCALES_G], f"±{args.accel_scale:g} g")
            self.accel_scale.setToolTip("Fixed y-axis of the accelerometer and linear acceleration plots")
            self.gyro_scale = self.combo([f"±{v:g} °/s" for v in GYRO_SCALES_DPS], f"±{args.gyro_scale:g} °/s")
            self.gyro_scale.setToolTip("Fixed y-axis of the gyroscope plot")
            self.accel_scale.currentIndexChanged.connect(self.apply_view)
            self.gyro_scale.currentIndexChanged.connect(self.apply_view)
            self.zero_btn = QtWidgets.QPushButton("Zero")
            self.zero_btn.setCheckable(True)
            self.zero_btn.setToolTip(
                "Subtract each channel's average over the last second (removes gravity and "
                "gyro offset) so small movements fit a small fixed scale. Plots only; "
                "features and CSV stay absolute.")
            self.zero_btn.toggled.connect(self.toggle_zero)
            self.zero_on_start = QtWidgets.QCheckBox("Zero on start")
            self.zero_on_start.setChecked(not args.no_zero)
            self.zero_on_start.setToolTip("Press Zero once, 1 s after streaming starts (a single offset, never re-adjusted)")
            self.reset_view_btn = QtWidgets.QPushButton("Reset view")
            self.reset_view_btn.setToolTip("Undo mouse-wheel zoom: back to the selected scales")
            self.reset_view_btn.clicked.connect(self.apply_view)
            view_bar = QtWidgets.QHBoxLayout()
            for w in (QtWidgets.QLabel("Plot scale: accel"), self.accel_scale, QtWidgets.QLabel("gyro"),
                      self.gyro_scale, self.zero_btn, self.zero_on_start, self.reset_view_btn,
                      QtWidgets.QLabel("(mouse wheel over a plot zooms its y-axis)")):
                view_bar.addWidget(w)
            view_bar.addStretch(1)
            layout.addLayout(view_bar)

            # --- calibration panel
            cal = QtWidgets.QGroupBox("Calibration and checks (keep the device still while one runs)")
            cal_layout = QtWidgets.QVBoxLayout(cal)
            cal_bar = QtWidgets.QHBoxLayout()
            self.cal_buttons = []
            for label, slot, tip in (
                ("Self-test", self.do_self_test, "BHI360 built-in accelerometer and gyroscope test"),
                ("Set axes (skin side down)", self.do_set_axes,
                 "Lay the device skin side down: the axis pointing up becomes +z (out of skin)"),
                ("Accel offsets", self.do_accel_foc, "Fast offset compensation; device still, skin side down"),
                ("Gyro calibration", self.do_gyro_cal, "Gyro re-trim and offsets; device still"),
                ("Save to board", self.do_save, "Store axes and offsets in the board's flash"),
                ("Clear", self.do_clear, "Forget the stored calibration (back to chip axes and offsets)"),
                ("Still check (10 s)", self.do_still, "Noise, gyro bias, |a| and gravity vector at rest"),
                ("Six-position check", self.do_six, "Each face up in turn; checks offsets, scale and axes"),
                ("Rotation check", self.do_rotation, "Turn the device 90° on the table about z"),
                ("Cancel check", self.cancel_wizard, "Stop the running check"),
            ):
                b = QtWidgets.QPushButton(label)
                b.setToolTip(tip)
                b.clicked.connect(slot)
                b.setEnabled(False)
                cal_bar.addWidget(b)
                self.cal_buttons.append(b)
            cal_bar.addStretch(1)
            cal_layout.addLayout(cal_bar)
            self.cal_info = QtWidgets.QLabel("")
            self.cal_info.setWordWrap(True)
            self.cal_info.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            cal_layout.addWidget(self.cal_info)
            self.wizard_label = QtWidgets.QLabel("")
            self.wizard_label.setStyleSheet("font-weight: bold; color: #1f4e9a")
            cal_layout.addWidget(self.wizard_label)
            layout.addWidget(cal)

            self.info = QtWidgets.QLabel("Not connected")
            self.info.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self.info)

            # --- plots: time (left), spectra / gravity (right)
            plots = pg.GraphicsLayoutWidget()
            layout.addWidget(plots, 4)
            self.curves, self.psd_curves, self.time_plots, self.psd_plots = {}, {}, {}, {}
            rows = (("a", "Accelerometer"), ("g", "Gyroscope"), ("l", "Linear acceleration (gravity removed)"))
            for row, (prefix, title) in enumerate(rows):
                tp = fixed_plot(plots, row, 0, f"{title} ({UNITS[prefix]})")
                self.time_plots[prefix] = tp
                for axis in ("x", "y", "z", "m"):
                    name = f"|{prefix}|" if axis == "m" else f"{prefix}{axis}"
                    self.curves[name] = tp.plot(pen=pg.mkPen(colours[axis], width=1.2), name=name)
                if prefix in PSD_RANGE:
                    fp = fixed_plot(plots, row, 1, f"{title} spectrum (Welch PSD)")
                    fp.setLogMode(y=True)
                    fp.setLabel("bottom", "frequency", "Hz")
                    self.psd_plots[prefix] = fp
                    for axis in ("x", "y", "z", "m"):
                        name = f"|{prefix}|" if axis == "m" else f"{prefix}{axis}"
                        self.psd_curves[name] = fp.plot(pen=pg.mkPen(colours[axis], width=1.2), name=name)
            self.time_plots["l"].setLabel("bottom", "time", "s")
            self.gravity_plot = fixed_plot(plots, 2, 1, "Gravity vector (g); z = out of skin once axes are set")
            self.gravity_plot.setLabel("bottom", "time", "s")
            self.gravity_curves = {axis: self.gravity_plot.plot(pen=pg.mkPen(colours[axis], width=1.2),
                                                                name=f"grav {axis}") for axis in "xyz"}
            plots.ci.layout.setColumnStretchFactor(0, 3)
            plots.ci.layout.setColumnStretchFactor(1, 2)

            # --- feature table + event log
            bottom = QtWidgets.QHBoxLayout()
            names = feat.TIME_FEATURES + feat.FREQ_FEATURES
            self.table = QtWidgets.QTableWidget(len(CHANNELS), len(names))
            self.table.setHorizontalHeaderLabels(list(names))
            self.table.setVerticalHeaderLabels(list(CHANNELS))
            self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            bottom.addWidget(self.table, 4)
            self.log = QtWidgets.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setMaximumBlockCount(500)
            self.log.setPlaceholderText("Motion events, accuracy changes, calibration and check results")
            bottom.addWidget(self.log, 2)
            layout.addLayout(bottom, 2)

            self.apply_view()
            self.rate.currentIndexChanged.connect(self.apply_view)
            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.timer.start(50)
            self.slow_timer = QtCore.QTimer(self)
            self.slow_timer.timeout.connect(self.update_analysis)
            self.slow_timer.start(500)

        @staticmethod
        def combo(items, current):
            c = QtWidgets.QComboBox()
            c.addItems(items)
            c.setCurrentText(current)
            return c

        def note(self, text: str):
            for line in text.splitlines():
                self.log.appendPlainText(time.strftime("%H:%M:%S  ") + line)

        # ---- connection and streaming
        def toggle_connect(self):
            if self.connected:
                self.worker.disconnect()
            else:
                self.connect_btn.setEnabled(False)
                self.worker.connect(args.address)

        def start_command(self) -> bytes:
            return proto.start_command(proto.RATES_HZ[self.rate.currentIndex()],
                                       proto.ACCEL_RANGES_G[self.accel_range.currentIndex()],
                                       proto.GYRO_RANGES_DPS[self.gyro_range.currentIndex()])

        def toggle_stream(self):
            if self.streaming:
                self.worker.send(bytes([proto.OP_STOP]))
            else:
                self.start_streaming()

        def start_streaming(self):
            self.stream.reset()
            self.zero_btn.setChecked(False)
            self.apply_view()
            if self.zero_on_start.isChecked():
                QtCore.QTimer.singleShot(int((ZERO_SECONDS + 0.5) * 1000), self.zero_after_start)
            self.worker.send(self.start_command())
            self.streaming = True  # optimistic; the next status confirms

        def zero_after_start(self):
            if self.streaming and not self.zero_btn.isChecked():
                self.zero_btn.setChecked(True)

        def toggle_record(self, on: bool):
            if on:
                path, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self, "Record IMU data", time.strftime("imu_%Y%m%d_%H%M%S.csv"), "CSV (*.csv)")
                if not path:
                    self.record_btn.setChecked(False)
                    return
                self.stream.start_csv(path)
                self.record_btn.setText("Stop recording")
            else:
                self.stream.stop_csv()
                self.record_btn.setText("Record CSV")

        # ---- calibration operations (run on the board)
        def confirm(self, text: str) -> bool:
            answer = QtWidgets.QMessageBox.question(self, "OpenGUT IMU", text)
            return answer == QtWidgets.QMessageBox.StandardButton.Yes

        def run_op(self, payload: bytes, name: str):
            self.resume_after_op = self.streaming
            self.pending_op = name
            self.pending_seen_busy = False
            self.pending_started = time.monotonic()
            self.note(f"{name}: started")
            self.worker.send(payload)

        def do_self_test(self):
            if self.confirm("Self-test: put the device down and keep it still for a few seconds. Start?"):
                self.run_op(bytes([proto.OP_SELF_TEST]), "self-test")

        def do_set_axes(self):
            if not self.streaming:
                self.note("set axes: start streaming first")
                return
            if not self.confirm("Lay the device SKIN SIDE DOWN on a flat table and keep it still.\n"
                                "The axis pointing up becomes +z (out of skin). Continue?"):
                return
            rows = self.stream.xyz(proto.KIND_ACCEL, 1.0)
            if not checks.capture_is_stable(rows):
                self.note("set axes: the device is moving (or no data yet); try again")
                return
            mean = rows.mean(axis=0)
            st = self.stream.status
            current = np.array(st.orientation if st else (1, 0, 0, 0, 1, 0, 0, 0, 1)).reshape(3, 3)
            m = checks.axis_remap_from_gravity(mean, current)
            self.note(f"set axes: accel {np.round(mean, 3).tolist()} g -> axes {m.flatten().tolist()}")
            self.run_op(proto.orientation_command(m), "axis remap")

        def do_accel_foc(self):
            if self.confirm("Accel offsets: device SKIN SIDE DOWN on a flat, level table (+z up), still. Start?"):
                self.run_op(bytes([proto.OP_ACCEL_FOC]), "accel offsets")

        def do_gyro_cal(self):
            if self.confirm("Gyro calibration: device still on the table (takes a few seconds). Start?"):
                self.run_op(bytes([proto.OP_GYRO_CAL]), "gyro calibration")

        def do_save(self):
            self.run_op(bytes([proto.OP_SAVE]), "save")

        def do_clear(self):
            if self.confirm("Forget the stored calibration on the board and reload the IMU?"):
                self.run_op(bytes([proto.OP_CLEAR]), "clear")

        def check_op_done(self, status: proto.ImuStatus):
            if not self.pending_op:
                return
            if status.state == STATE_BUSY or status.op_result == OP_RUNNING:
                self.pending_seen_busy = True
                return
            if not self.pending_seen_busy and time.monotonic() - self.pending_started < 2.5:
                return
            self.note(status.op_text or f"{self.pending_op}: done")
            self.note(status.calibration_summary())
            self.pending_op = None
            if self.resume_after_op and status.state == STATE_READY:
                self.resume_after_op = False
                self.start_streaming()

        # ---- checks (run in the viewer on streamed data)
        def begin_check(self, wizard: dict, text: str):
            if not self.streaming:
                self.start_streaming()
            self.wizard = wizard
            self.wizard_label.setText(text)
            self.note(f"{wizard['kind']} check started")

        def do_still(self):
            self.begin_check({"kind": "still", "t_start": None, "seconds": 10.0},
                             "Still check: keep the device still...")

        def do_six(self):
            self.begin_check({"kind": "six", "step": 0, "captures": {}, "held_since": None}, "")

        def do_rotation(self):
            self.begin_check({"kind": "rotation", "phase": "settle", "held_since": None, "t0": None},
                             "Rotation check: put the device flat on the table, skin side down, still...")

        def cancel_wizard(self):
            if self.wizard:
                self.note(f"{self.wizard['kind']} check cancelled")
            self.wizard = None
            self.wizard_label.setText("")

        def finish_check(self, report: checks.Report):
            path = save_report(report, self.stream.status)
            self.note(report.text())
            self.note(f"report saved: {path}")
            self.wizard_label.setText(f"{report.test}: {'PASS' if report.passed else 'FAIL'} (details in the log)")
            self.wizard = None

        def held(self, w: dict, condition: bool) -> float:
            if condition:
                w["held_since"] = w["held_since"] or time.monotonic()
                return time.monotonic() - w["held_since"]
            w["held_since"] = None
            return 0.0

        def step_wizard(self):
            w = self.wizard
            if w is None or not self.streaming:
                return
            accel = self.stream.xyz(proto.KIND_ACCEL, 1.0)
            stable = checks.capture_is_stable(accel)
            mean = accel.mean(axis=0) if len(accel) else np.zeros(3)
            t_now = self.stream.now()

            if w["kind"] == "still":
                if w["t_start"] is None:
                    if len(accel) > 10:
                        w["t_start"] = t_now
                    return
                left = w["seconds"] - (t_now - w["t_start"])
                if left > 0:
                    self.wizard_label.setText(f"Still check: keep the device still... {left:4.1f} s")
                    return
                span = w["seconds"]
                self.finish_check(checks.still_check(self.stream.xyz(proto.KIND_ACCEL, span),
                                                     self.stream.xyz(proto.KIND_GYRO, span),
                                                     self.stream.xyz(proto.KIND_GRAVITY, span)))

            elif w["kind"] == "six":
                key, text, expected = checks.POSITIONS[w["step"]]
                k = int(np.argmax(np.abs(expected)))
                aligned = len(accel) > 0 and abs(mean[k]) > 0.8 and np.sign(mean[k]) == np.sign(expected[k])
                hold = self.held(w, aligned and stable)
                state = f"holding {hold:3.1f}/2 s" if hold else ("move it still" if aligned else "not in position")
                self.wizard_label.setText(f"Six-position {w['step'] + 1}/6: {text}.   "
                                          f"accel {np.round(mean, 2).tolist()} g, {state}")
                if hold >= 2.0:
                    w["captures"][key] = self.stream.xyz(proto.KIND_ACCEL, 1.5).mean(axis=0)
                    self.note(f"six-position {key}: {np.round(w['captures'][key], 4).tolist()} g")
                    QtWidgets.QApplication.beep()
                    w["step"] += 1
                    w["held_since"] = None
                    if w["step"] == len(checks.POSITIONS):
                        self.finish_check(checks.six_position_check(w["captures"]))

            elif w["kind"] == "rotation":
                if w["phase"] == "settle":
                    if self.held(w, stable) > 1.0:
                        w["phase"] = "turn"
                        w["t0"] = t_now - 0.2
                        w["held_since"] = None
                        QtWidgets.QApplication.beep()
                    return
                gyro = self.stream.buffers[proto.KIND_GYRO].since(w["t0"])
                angle = float(np.trapezoid(gyro[:, 3], gyro[:, 0])) if len(gyro) > 1 else 0.0
                moved = len(gyro) > 0 and float(np.max(np.abs(gyro[:, 3]))) > 10.0
                # turning about the vertical leaves the accelerometer steady: "still" needs the gyro too
                recent = self.stream.xyz(proto.KIND_GYRO, 0.5)
                turning = len(recent) == 0 or float(np.max(np.abs(recent))) > 2.0
                hold = self.held(w, moved and stable and not turning)
                self.wizard_label.setText(f"Rotation check: turn the device 90° on the table (either way), "
                                          f"then hold still.   turned {angle:6.1f}°")
                if hold > 1.0:
                    self.finish_check(checks.rotation_check(gyro[:, 0], gyro[:, 3]))

        # ---- event pump
        def tick(self):
            while True:
                try:
                    kind, value = self.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "data":
                    self.stream.on_data(value)
                elif kind == "status":
                    self.on_status(proto.parse_status(value))
                elif kind == "connected":
                    self.connected = True
                    self.link = value
                    self.connect_btn.setText("Disconnect")
                    self.connect_btn.setEnabled(True)
                    self.reinit_btn.setEnabled(True)
                    self.note(f"connected: {value}")
                elif kind == "disconnected":
                    self.connected = False
                    self.streaming = False
                    self.wizard = None
                    self.pending_op = None
                    self.connect_btn.setText("Connect")
                    self.connect_btn.setEnabled(True)
                    self.start_btn.setEnabled(False)
                    self.reinit_btn.setEnabled(False)
                    for b in self.cal_buttons:
                        b.setEnabled(False)
                    self.info.setText("Disconnected")
                    self.note("disconnected")
                elif kind in ("log", "error"):
                    self.info.setText(str(value))
                    if kind == "error":
                        self.connect_btn.setEnabled(True)
                        self.note(str(value))
            self.show_events()
            self.update_plots()
            self.step_wizard()

        def show_events(self):
            new = self.stream.event_total - self.events_shown
            if new <= 0:
                return
            for t, k, x, y in list(self.stream.events)[-min(new, len(self.stream.events)):]:
                if k == proto.KIND_ACCURACY:
                    self.note(f"t={t:8.2f} s  accuracy: sensor {x} -> {y}/3")
                else:
                    self.note(f"t={t:8.2f} s  {proto.KIND_NAMES[k].replace('_', '-')}")
            self.events_shown = self.stream.event_total

        def on_status(self, status: proto.ImuStatus):
            self.stream.on_status(status)
            self.streaming = status.state == STATE_STREAMING
            idle = self.connected and status.state in (STATE_READY, STATE_STREAMING)
            self.start_btn.setEnabled(idle)
            self.start_btn.setText("Stop" if self.streaming else "Start")
            for b in self.cal_buttons:
                b.setEnabled(idle)
            self.check_op_done(status)
            measured = []
            for kind in (proto.KIND_ACCEL, proto.KIND_GYRO, proto.KIND_GRAVITY):
                _, fs = self.stream.window(kind, 2.0)
                measured.append(f"{proto.KIND_NAMES[kind]} {fs:.1f} Hz")
            self.info.setText(f"{self.link} | {status.summary()} | received: {', '.join(measured)}, "
                              f"lost packets {self.stream.lost_packets}")
            self.cal_info.setText(
                f"{status.calibration_summary()} | offsets accel {list(status.accel_offset)}, "
                f"gyro {list(status.gyro_offset)}, gyro re-trim {list(status.gyro_crt)}"
                + (f" | {status.op_text}" if status.op_text else ""))

        # ---- fixed scales
        def apply_view(self):
            a = ACCEL_SCALES_G[self.accel_scale.currentIndex()]
            g = GYRO_SCALES_DPS[self.gyro_scale.currentIndex()]
            self.time_plots["a"].setYRange(-a, a, padding=0)
            self.time_plots["l"].setYRange(-a, a, padding=0)
            self.time_plots["g"].setYRange(-g, g, padding=0)
            self.gravity_plot.setYRange(-GRAVITY_SCALE_G, GRAVITY_SCALE_G, padding=0)
            nyquist = proto.RATES_HZ[self.rate.currentIndex()] / 2
            for prefix, plot in self.psd_plots.items():
                lo, hi = PSD_RANGE[prefix]
                plot.setYRange(np.log10(lo), np.log10(hi), padding=0)
                plot.setXRange(0, nyquist, padding=0)

        def toggle_zero(self, on: bool):
            self.baseline = {}
            if on:
                for name, (t, x, fs) in self.stream.channels(ZERO_SECONDS).items():
                    if x.size:
                        self.baseline[name] = float(np.mean(x))
            self.zero_btn.setText("Zeroed" if on else "Zero")

        def update_plots(self):
            seconds = self.window_s.value()
            t_end = 0.0
            for name, (t, x, fs) in self.stream.channels(seconds).items():
                self.curves[name].setData(t, x - self.baseline.get(name, 0.0))
                if t.size:
                    t_end = max(t_end, t[-1])
            rows = self.stream.buffers[proto.KIND_GRAVITY].last(seconds)
            for i, axis in enumerate("xyz"):
                self.gravity_curves[axis].setData(rows[:, 0], rows[:, 1 + i])
            # x follows the newest sample over a fixed-width window; y never auto-ranges
            for plot in list(self.time_plots.values()) + [self.gravity_plot]:
                plot.setXRange(max(0.0, t_end - seconds), max(seconds, t_end), padding=0)

        def update_analysis(self):
            seconds = self.window_s.value()
            for name, (t, x, fs) in self.stream.channels(seconds).items():
                if name in self.psd_curves and x.size >= 16 and fs > 0:
                    f, p = feat.psd(x, fs)
                    self.psd_curves[name].setData(f[1:], np.maximum(p[1:], 1e-12))
            table = self.stream.features(seconds)
            names = feat.TIME_FEATURES + feat.FREQ_FEATURES
            for r, ch in enumerate(CHANNELS):
                for c, n in enumerate(names):
                    v = table[ch][n]
                    item = QtWidgets.QTableWidgetItem("" if np.isnan(v) else f"{v:.4g}")
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    self.table.setItem(r, c, item)

        def closeEvent(self, event):
            self.stream.stop_csv()
            if self.connected:
                try:
                    self.worker.disconnect().result(timeout=5)
                except Exception:
                    pass
            event.accept()

    app = QtWidgets.QApplication(sys.argv)
    win = Window()
    win.show()
    if args.autoconnect:
        win.toggle_connect()
    return app.exec()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--headless", action="store_true", help="no GUI: stream, then print stats and features")
    parser.add_argument("--test", choices=("stream", "still", "selftest", "calibrate", "soak"),
                        help="headless test to run (implies --headless); soak = stream for -s seconds")
    parser.add_argument("--level-limit", type=float, default=2.0,
                        help="calibrate: maximum tilt from level, degrees")
    parser.add_argument("-s", "--seconds", type=float, default=10.0, help="headless streaming time")
    parser.add_argument("--csv", help="headless: save samples to this CSV (long format t_s,sensor,x,y,z)")
    parser.add_argument("--address", help="BLE address (default: nearest OpenGUT board with an IMU)")
    parser.add_argument("--rate", type=int, default=proto.DEFAULT_RATE_HZ, choices=proto.RATES_HZ)
    parser.add_argument("--accel-range", type=int, default=proto.DEFAULT_ACCEL_RANGE_G, choices=proto.ACCEL_RANGES_G)
    parser.add_argument("--gyro-range", type=int, default=proto.DEFAULT_GYRO_RANGE_DPS,
                        choices=proto.GYRO_RANGES_DPS)
    parser.add_argument("--window", type=float, default=5.0, help="analysis window in seconds")
    parser.add_argument("--accel-scale", type=float, default=0.1, choices=ACCEL_SCALES_G,
                        help="GUI: fixed accelerometer plot scale, ± g")
    parser.add_argument("--gyro-scale", type=float, default=10, choices=GYRO_SCALES_DPS,
                        help="GUI: fixed gyroscope plot scale, ± °/s")
    parser.add_argument("--no-zero", action="store_true", help="GUI: do not zero the plots when streaming starts")
    parser.add_argument("--autoconnect", action="store_true", help="GUI: connect at start")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.test or args.headless:
        args.test = args.test or "stream"
        sys.exit(Headless(args).run())
    sys.exit(run_gui(args))


if __name__ == "__main__":
    main()
