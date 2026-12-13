"""OpenGUT IMU viewer: live accelerometer + gyroscope over BLE from the IMU test firmware.

    python imu_viewer.py                      # GUI
    python imu_viewer.py --headless -s 10     # connect, stream 10 s, print stats and features
    python imu_viewer.py --headless -s 30 --csv run1.csv

The GUI shows the last N seconds of each axis (time domain), their Welch spectra
(frequency domain) and a feature table computed over the same window.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import queue
import sys
import threading
import time
from collections import OrderedDict

import numpy as np

import imu_features as feat
import imu_protocol as proto

CHANNELS = ("ax", "ay", "az", "|a|", "gx", "gy", "gz", "|g|")

# Fixed plot scales (no auto-ranging). Time plots: ± value; spectra: (low, high) in units²/Hz.
ACCEL_SCALES_G = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0)
GYRO_SCALES_DPS = (1, 2, 5, 10, 25, 50, 100, 250)
PSD_RANGE = {"a": (1e-9, 1e-1), "g": (1e-5, 1e3)}
ZERO_SECONDS = 1.0
UNITS = {"a": "g", "g": "°/s"}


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

    def last(self, seconds: float) -> np.ndarray:
        if self.count == 0:
            return np.zeros((0, 4))
        idx = (self.head - self.count + np.arange(self.count)) % self.capacity
        rows = self.data[idx]
        return rows[rows[:, 0] >= rows[-1, 0] - seconds]


class ImuStream:
    """Decodes packets, keeps per-sensor buffers in physical units, writes CSV."""

    def __init__(self, seconds: float = 120.0, max_rate: float = 400.0):
        capacity = int(seconds * max_rate)
        self.buffers = {proto.KIND_ACCEL: Ring(capacity), proto.KIND_GYRO: Ring(capacity)}
        self.status: proto.ImuStatus | None = None
        self.reset()
        self.csv_file = None
        self.csv_writer = None
        self.pending: OrderedDict[int, list] = OrderedDict()

    def reset(self):
        for ring in self.buffers.values():
            ring.clear()
        self.last_seq = None
        self.lost_packets = 0
        self.packets = 0
        self.records = {proto.KIND_ACCEL: 0, proto.KIND_GYRO: 0}
        self.tick_base = {}
        self.last_ticks = {}
        self.t0 = None

    # timestamps: 32-bit 1/64000 s ticks, unwrapped per sensor, relative to first sample
    def _seconds(self, kind: int, ticks: int) -> float:
        base = self.tick_base.get(kind, 0)
        if kind in self.last_ticks and ticks < self.last_ticks[kind] - (1 << 31):
            base += 1 << 32
            self.tick_base[kind] = base
        self.last_ticks[kind] = ticks
        if self.t0 is None:
            self.t0 = ticks + base
        return (ticks + base - self.t0) / proto.TICKS_PER_SECOND

    def scale(self, kind: int) -> float:
        if self.status is None:
            rng = 8 if kind == proto.KIND_ACCEL else 2000
        else:
            rng = self.status.accel_range_g if kind == proto.KIND_ACCEL else self.status.gyro_range_dps
        return rng / 32768.0

    def on_status(self, status: proto.ImuStatus):
        self.status = status

    def on_data(self, payload: bytes):
        seq, records = proto.parse_data(payload)
        if self.last_seq is not None:
            gap = (seq - self.last_seq - 1) & 0xFF
            if gap and seq != 0:
                self.lost_packets += gap
        self.last_seq = seq
        self.packets += 1
        rows = {proto.KIND_ACCEL: [], proto.KIND_GYRO: []}
        for kind, ticks, x, y, z in records:
            if kind not in rows:
                continue
            s = self.scale(kind)
            t = self._seconds(kind, ticks)
            rows[kind].append((t, x * s, y * s, z * s))
            self.records[kind] += 1
            if self.csv_writer is not None:
                self._csv_add(kind, ticks, t, x * s, y * s, z * s)
        for kind, r in rows.items():
            if r:
                self.buffers[kind].extend(np.asarray(r))

    # CSV: one row per timestamp with all six readings (accel and gyro share timestamps)
    def start_csv(self, path: str):
        self.stop_csv()
        self.csv_file = open(path, "w", newline="")
        self.csv_writer = csv.writer(self.csv_file)
        self.csv_writer.writerow(["t_s", "ticks", "ax_g", "ay_g", "az_g", "gx_dps", "gy_dps", "gz_dps"])
        self.pending.clear()

    def _csv_add(self, kind, ticks, t, x, y, z):
        entry = self.pending.setdefault(ticks, [t, None, None])
        entry[1 + kind] = (x, y, z)
        while self.pending and (
            all(v is not None for v in next(iter(self.pending.values()))[1:]) or len(self.pending) > 64
        ):
            key, (t0, acc, gyr) = self.pending.popitem(last=False)
            blank = ("", "", "")
            self.csv_writer.writerow([f"{t0:.6f}", key, *(acc or blank), *(gyr or blank)])

    def stop_csv(self):
        if self.csv_file is not None:
            for key, (t0, acc, gyr) in self.pending.items():
                blank = ("", "", "")
                self.csv_writer.writerow([f"{t0:.6f}", key, *(acc or blank), *(gyr or blank)])
            self.pending.clear()
            self.csv_file.close()
        self.csv_file = None
        self.csv_writer = None

    # analysis over the last `seconds`
    def window(self, kind: int, seconds: float) -> tuple[np.ndarray, float]:
        rows = self.buffers[kind].last(seconds)
        if len(rows) < 2:
            return rows, 0.0
        span = rows[-1, 0] - rows[0, 0]
        return rows, (len(rows) - 1) / span if span > 0 else 0.0

    def channels(self, seconds: float) -> dict[str, tuple[np.ndarray, np.ndarray, float]]:
        out = {}
        for kind, prefix in ((proto.KIND_ACCEL, "a"), (proto.KIND_GYRO, "g")):
            rows, fs = self.window(kind, seconds)
            t = rows[:, 0]
            for i, axis in enumerate("xyz"):
                out[f"{prefix}{axis}"] = (t, rows[:, 1 + i], fs)
            out[f"|{prefix}|"] = (t, np.linalg.norm(rows[:, 1:4], axis=1), fs)
        return out

    def features(self, seconds: float) -> dict[str, dict[str, float]]:
        return {name: feat.all_features(x, fs) for name, (t, x, fs) in self.channels(seconds).items()}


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

        self.events.put(("log", "Scanning for OpenGUT-IMU..."))
        if address:
            device = await BleakScanner.find_device_by_address(address, timeout=10.0)
        else:
            device = await BleakScanner.find_device_by_filter(
                lambda d, adv: (d.name or adv.local_name or "").startswith(proto.DEVICE_NAME_PREFIX)
                or proto.SERVICE_UUID in [u.lower() for u in adv.service_uuids],
                timeout=15.0,
            )
        if device is None:
            self.events.put(("error", "No OpenGUT-IMU device found"))
            return False
        self.events.put(("log", f"Connecting to {device.name} ({device.address})..."))
        client = BleakClient(device, disconnected_callback=lambda c: self.events.put(("disconnected", None)))
        await client.connect()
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


# --------------------------------------------------------------------------- headless


def run_headless(args):
    events: queue.Queue = queue.Queue()
    worker = BleWorker(events)
    stream = ImuStream()

    def pump(timeout: float):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                kind, value = events.get(timeout=0.05)
            except queue.Empty:
                continue
            if kind == "data":
                stream.on_data(value)
            elif kind == "status":
                stream.on_status(proto.parse_status(value))
            elif kind in ("log", "connected", "error"):
                print(f"[{kind}] {value}")
            elif kind == "disconnected":
                print("[disconnected]")

    ok = worker.connect(args.address).result(timeout=40)
    pump(0.5)
    if not ok:
        return 1
    print("[status]", stream.status.summary() if stream.status else "none")
    if stream.status and stream.status.state == 3:
        print("IMU bring-up failed on the board; see status above.")
        worker.disconnect().result(timeout=10)
        return 2

    if args.csv:
        stream.start_csv(args.csv)
    worker.send(proto.start_command(args.rate, args.accel_range, args.gyro_range)).result(timeout=10)
    pump(1.0)
    stream.reset()
    started = time.monotonic()
    while time.monotonic() - started < args.seconds:
        pump(1.0)
        a = stream.records[proto.KIND_ACCEL]
        g = stream.records[proto.KIND_GYRO]
        print(f"  {time.monotonic() - started:5.1f} s  accel {a}  gyro {g}  lost packets {stream.lost_packets}")
    worker.send(bytes([proto.OP_STOP])).result(timeout=10)
    pump(1.5)
    stream.stop_csv()

    print("[status]", stream.status.summary() if stream.status else "none")
    for kind, name in ((proto.KIND_ACCEL, "accel"), (proto.KIND_GYRO, "gyro")):
        rows, fs = stream.window(kind, args.seconds + 5)
        print(f"{name}: {len(rows)} samples, measured rate {fs:.2f} Hz")
    window = min(args.window, args.seconds)
    table = stream.features(window)
    names = feat.TIME_FEATURES + feat.FREQ_FEATURES
    print(f"\nFeatures over the last {window:g} s")
    print("channel " + " ".join(f"{n[:11]:>11}" for n in names))
    for ch in CHANNELS:
        print(f"{ch:7} " + " ".join(f"{table[ch][n]:11.4g}" for n in names))
    worker.disconnect().result(timeout=10)
    return 0


# --------------------------------------------------------------------------- GUI


def run_gui(args):
    import pyqtgraph as pg
    from PyQt6 import QtCore, QtWidgets

    pg.setConfigOptions(antialias=True, background="w", foreground="k")
    colours = {"x": (214, 39, 40), "y": (44, 160, 44), "z": (31, 119, 180), "m": (90, 90, 90)}

    class Window(QtWidgets.QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("OpenGUT IMU viewer")
            self.resize(1400, 900)
            self.events: queue.Queue = queue.Queue()
            self.worker = BleWorker(self.events)
            self.stream = ImuStream()
            self.connected = False
            self.streaming = False

            central = QtWidgets.QWidget()
            self.setCentralWidget(central)
            layout = QtWidgets.QVBoxLayout(central)

            bar = QtWidgets.QHBoxLayout()
            self.connect_btn = QtWidgets.QPushButton("Connect")
            self.connect_btn.clicked.connect(self.toggle_connect)
            self.rate = QtWidgets.QComboBox()
            self.rate.addItems([f"{r} Hz" for r in proto.RATES_HZ])
            self.rate.setCurrentText(f"{args.rate} Hz")
            self.accel_range = QtWidgets.QComboBox()
            self.accel_range.addItems([f"±{r} g" for r in proto.ACCEL_RANGES_G])
            self.accel_range.setCurrentText(f"±{args.accel_range} g")
            self.gyro_range = QtWidgets.QComboBox()
            self.gyro_range.addItems([f"±{r} °/s" for r in proto.GYRO_RANGES_DPS])
            self.gyro_range.setCurrentText(f"±{args.gyro_range} °/s")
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
            self.accel_scale = QtWidgets.QComboBox()
            self.accel_scale.addItems([f"±{v:g} g" for v in ACCEL_SCALES_G])
            self.accel_scale.setCurrentText(f"±{args.accel_scale:g} g")
            self.accel_scale.setToolTip("Fixed y-axis of the accelerometer plot")
            self.gyro_scale = QtWidgets.QComboBox()
            self.gyro_scale.addItems([f"±{v:g} °/s" for v in GYRO_SCALES_DPS])
            self.gyro_scale.setCurrentText(f"±{args.gyro_scale:g} °/s")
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
            self.baseline: dict[str, float] = {}
            self.reinit_btn = QtWidgets.QPushButton("Re-init IMU")
            self.reinit_btn.setEnabled(False)
            self.reinit_btn.clicked.connect(lambda: self.worker.send(bytes([proto.OP_REINIT])))
            for w in (self.connect_btn, QtWidgets.QLabel("Rate"), self.rate, QtWidgets.QLabel("Accel"),
                      self.accel_range, QtWidgets.QLabel("Gyro"), self.gyro_range, self.start_btn,
                      self.window_s, self.record_btn, self.reinit_btn):
                bar.addWidget(w)
            bar.addStretch(1)
            layout.addLayout(bar)

            view_bar = QtWidgets.QHBoxLayout()
            for w in (QtWidgets.QLabel("Plot scale: accel"), self.accel_scale, QtWidgets.QLabel("gyro"),
                      self.gyro_scale, self.zero_btn, self.zero_on_start, self.reset_view_btn,
                      QtWidgets.QLabel("(mouse wheel over a plot zooms its y-axis)")):
                view_bar.addWidget(w)
            view_bar.addStretch(1)
            layout.addLayout(view_bar)

            self.info = QtWidgets.QLabel("Not connected")
            self.info.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self.info)

            plots = pg.GraphicsLayoutWidget()
            layout.addWidget(plots, 3)
            self.curves = {}
            self.psd_curves = {}
            self.time_plots = {}
            self.psd_plots = {}
            for row, (prefix, title) in enumerate((("a", "Accelerometer"), ("g", "Gyroscope"))):
                tp = plots.addPlot(row=row, col=0, title=f"{title} ({UNITS[prefix]})")
                tp.addLegend(offset=(5, 5))
                tp.showGrid(x=True, y=True, alpha=0.3)
                tp.setLabel("bottom", "time", "s")
                tp.setMouseEnabled(x=False, y=True)
                tp.disableAutoRange()
                tp.hideButtons()
                self.time_plots[prefix] = tp
                fp = plots.addPlot(row=row, col=1, title=f"{title} spectrum (Welch PSD)")
                fp.setLogMode(y=True)
                fp.showGrid(x=True, y=True, alpha=0.3)
                fp.setLabel("bottom", "frequency", "Hz")
                fp.addLegend(offset=(5, 5))
                fp.setMouseEnabled(x=False, y=True)
                fp.disableAutoRange()
                fp.hideButtons()
                self.psd_plots[prefix] = fp
                for axis in ("x", "y", "z", "m"):
                    name = f"|{prefix}|" if axis == "m" else f"{prefix}{axis}"
                    pen = pg.mkPen(colours[axis], width=1.2)
                    self.curves[name] = tp.plot(pen=pen, name=name)
                    self.psd_curves[name] = fp.plot(pen=pen, name=name)
            plots.ci.layout.setColumnStretchFactor(0, 3)
            plots.ci.layout.setColumnStretchFactor(1, 2)
            self.apply_view()
            self.rate.currentIndexChanged.connect(self.apply_view)

            names = feat.TIME_FEATURES + feat.FREQ_FEATURES
            self.table = QtWidgets.QTableWidget(len(CHANNELS), len(names))
            self.table.setHorizontalHeaderLabels(list(names))
            self.table.setVerticalHeaderLabels(list(CHANNELS))
            self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            layout.addWidget(self.table, 1)

            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.timer.start(50)
            self.slow_timer = QtCore.QTimer(self)
            self.slow_timer.timeout.connect(self.update_analysis)
            self.slow_timer.start(500)

        # ---- controls
        def toggle_connect(self):
            if self.connected:
                self.worker.disconnect()
            else:
                self.connect_btn.setEnabled(False)
                self.worker.connect(args.address)

        def toggle_stream(self):
            if self.streaming:
                self.worker.send(bytes([proto.OP_STOP]))
            else:
                self.stream.reset()
                self.zero_btn.setChecked(False)
                self.apply_view()
                if self.zero_on_start.isChecked():
                    QtCore.QTimer.singleShot(int((ZERO_SECONDS + 0.5) * 1000), self.zero_after_start)
                self.worker.send(proto.start_command(
                    proto.RATES_HZ[self.rate.currentIndex()],
                    proto.ACCEL_RANGES_G[self.accel_range.currentIndex()],
                    proto.GYRO_RANGES_DPS[self.gyro_range.currentIndex()]))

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
                elif kind == "disconnected":
                    self.connected = False
                    self.streaming = False
                    self.connect_btn.setText("Connect")
                    self.connect_btn.setEnabled(True)
                    self.start_btn.setEnabled(False)
                    self.reinit_btn.setEnabled(False)
                    self.info.setText("Disconnected")
                elif kind in ("log", "error"):
                    self.info.setText(str(value))
                    if kind == "error":
                        self.connect_btn.setEnabled(True)
            self.update_plots()

        def on_status(self, status: proto.ImuStatus):
            self.stream.on_status(status)
            self.streaming = status.state == 2
            self.start_btn.setEnabled(self.connected and status.state in (1, 2))
            self.start_btn.setText("Stop" if self.streaming else "Start")
            measured = []
            for kind, name in ((proto.KIND_ACCEL, "accel"), (proto.KIND_GYRO, "gyro")):
                _, fs = self.stream.window(kind, 2.0)
                measured.append(f"{name} {fs:.1f} Hz")
            self.info.setText(
                f"{getattr(self, 'link', '')} | {status.summary()} | received: {', '.join(measured)}, "
                f"lost packets {self.stream.lost_packets}")

        # ---- fixed scales
        def apply_view(self):
            a = ACCEL_SCALES_G[self.accel_scale.currentIndex()]
            g = GYRO_SCALES_DPS[self.gyro_scale.currentIndex()]
            self.time_plots["a"].setYRange(-a, a, padding=0)
            self.time_plots["g"].setYRange(-g, g, padding=0)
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
            # x follows the newest sample over a fixed-width window; y never auto-ranges
            for plot in self.time_plots.values():
                plot.setXRange(max(0.0, t_end - seconds), max(seconds, t_end), padding=0)

        def update_analysis(self):
            seconds = self.window_s.value()
            channels = self.stream.channels(seconds)
            for name, (t, x, fs) in channels.items():
                if x.size >= 16 and fs > 0:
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
    parser.add_argument("-s", "--seconds", type=float, default=10.0, help="headless streaming time")
    parser.add_argument("--csv", help="headless: save samples to this CSV")
    parser.add_argument("--address", help="BLE address (default: first OpenGUT-IMU found)")
    parser.add_argument("--rate", type=int, default=200, choices=proto.RATES_HZ)
    parser.add_argument("--accel-range", type=int, default=8, choices=proto.ACCEL_RANGES_G)
    parser.add_argument("--gyro-range", type=int, default=2000, choices=proto.GYRO_RANGES_DPS)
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
    sys.exit(run_headless(args) if args.headless else run_gui(args))


if __name__ == "__main__":
    main()
