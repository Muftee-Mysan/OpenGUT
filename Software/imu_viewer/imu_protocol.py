"""BLE protocol of the OpenGUT IMU service.

Served by the OpenGUT firmware from v1.2.0 (Firmware/src/ble_imu.h, imu.h) next to
its main service. See Firmware/README.md, "IMU service".
"""

from __future__ import annotations

import struct
from dataclasses import dataclass


def _uuid(short_id: int) -> str:
    return f"{0x4F470000 | short_id:08x}-7e2b-4c5e-9b3a-2d6f70656e47"


SERVICE_UUID = _uuid(0x0101)
DATA_UUID = _uuid(0x0102)
CONTROL_UUID = _uuid(0x0103)
STATUS_UUID = _uuid(0x0104)

BOARD_NAME_PREFIX = "OpenGUT-"  # boards advertise as OpenGUT-XXXX

KIND_ACCEL = 0  # corrected accelerometer (accel range / 32768 g per count)
KIND_GYRO = 1  # corrected gyroscope (gyro range / 32768 deg/s per count)
KIND_GRAVITY = 2  # gravity vector (accel scale)
KIND_LINEAR_ACCEL = 3  # linear acceleration, gravity removed (accel scale)
KIND_ANY_MOTION = 4  # event
KIND_NO_MOTION = 5  # event
KIND_ACCURACY = 6  # x = BHI360 sensor id, y = accuracy 0-3
KIND_NAMES = {0: "accel", 1: "gyro", 2: "gravity", 3: "linear_accel", 4: "any_motion", 5: "no_motion", 6: "accuracy"}
XYZ_KINDS = (KIND_ACCEL, KIND_GYRO, KIND_GRAVITY, KIND_LINEAR_ACCEL)

TICKS_PER_SECOND = 64000.0  # BHI360 timestamp unit: 15.625 us

OP_START = 0x01
OP_STOP = 0x02
OP_REINIT = 0x03
OP_SELF_TEST = 0x10
OP_ACCEL_FOC = 0x11
OP_GYRO_CAL = 0x12
OP_SAVE = 0x13
OP_CLEAR = 0x14
OP_ORIENTATION = 0x15

STREAM_LINEAR_ACCEL = 0x01
STREAM_MOTION_EVENTS = 0x02

DEFAULT_RATE_HZ = 100
DEFAULT_ACCEL_RANGE_G = 4
DEFAULT_GYRO_RANGE_DPS = 250
DEFAULT_GRAVITY_RATE_HZ = 50

RATES_HZ = (25, 50, 100, 200, 400)
ACCEL_RANGES_G = (2, 4, 8, 16)
GYRO_RANGES_DPS = (125, 250, 500, 1000, 2000)

STATES = {0: "booting", 1: "ready", 2: "streaming", 3: "error", 4: "busy (keep still)", 5: "absent / off"}
OPS = {0: "none", 1: "self-test", 2: "accel offsets", 3: "gyro calibration", 4: "save", 5: "clear", 6: "axis remap"}
CAL_STORED, CAL_ORIENTATION, CAL_ACCEL_OFFSETS, CAL_GYRO_OFFSETS, CAL_GYRO_CRT = 1, 2, 4, 8, 16
SELF_TEST_NOT_RUN = 0xFF
STAGES = {
    1: "reset pin",
    2: "I2C bus",
    3: "API init",
    4: "chip ID",
    5: "soft reset",
    6: "host interface",
    7: "firmware upload",
    8: "boot from RAM",
    9: "kernel version",
    10: "sensor list",
    11: "calibration",
    12: "done",
}

_RECORD = struct.Struct("<BIhhh")
_STATUS_V1 = struct.Struct("<BBBbBBBBHHHffII")
_STATUS_V2 = struct.Struct("<ffBBBbBBBB3h3h3B9b")
_STATUS_V3 = struct.Struct("<BBII")
USER_RECORD, USER_LIVE = 1, 2


def start_command(
    rate_hz: int = DEFAULT_RATE_HZ,
    accel_range_g: int = DEFAULT_ACCEL_RANGE_G,
    gyro_range_dps: int = DEFAULT_GYRO_RANGE_DPS,
    gravity_rate_hz: int | None = None,
    flags: int = STREAM_LINEAR_ACCEL | STREAM_MOTION_EVENTS,
) -> bytes:
    if gravity_rate_hz is None:
        gravity_rate_hz = min(rate_hz, DEFAULT_GRAVITY_RATE_HZ)
    return struct.pack("<BHHHHB", OP_START, rate_hz, accel_range_g, gyro_range_dps, gravity_rate_hz, flags)


def orientation_command(matrix) -> bytes:
    values = [int(v) for row in matrix for v in (row if hasattr(row, "__len__") else [row])]
    assert len(values) == 9 and all(v in (-1, 0, 1) for v in values)
    return struct.pack("<B9b", OP_ORIENTATION, *values)


@dataclass
class ImuStatus:
    version: int
    state: int
    init_stage: int
    last_result: int
    sensor_error: int
    product_id: int
    chip_id: int
    boot_status: int
    kernel_version: int
    accel_range_g: int
    gyro_range_dps: int
    accel_rate_hz: float
    gyro_rate_hz: float
    records_sent: int
    records_dropped: int
    # version 2
    gravity_rate_hz: float = 0.0
    linear_accel_rate_hz: float = 0.0
    accuracy_accel: int = 0
    accuracy_gyro: int = 0
    op: int = 0
    op_result: int = 0
    self_test_accel: int = SELF_TEST_NOT_RUN
    self_test_gyro: int = SELF_TEST_NOT_RUN
    calib_flags: int = 0
    gyro_crt_status: int = 0
    accel_offset: tuple = (0, 0, 0)
    gyro_offset: tuple = (0, 0, 0)
    gyro_crt: tuple = (0, 0, 0)
    orientation: tuple = (1, 0, 0, 0, 1, 0, 0, 0, 1)
    # version 3 (main firmware)
    users: int = 0
    log_open: int = 0
    log_records: int = 0
    log_dropped: int = 0

    @property
    def op_name(self) -> str:
        return OPS.get(self.op, f"op {self.op}")

    @property
    def op_text(self) -> str:
        if self.op == 0:
            return ""
        if self.op_result == 1:
            return f"{self.op_name}: running"
        return f"{self.op_name}: {'OK' if self.op_result == 0 else f'failed ({self.op_result})'}"

    def calibration_summary(self) -> str:
        flags = []
        if self.calib_flags & CAL_STORED:
            flags.append("stored")
        if self.calib_flags & CAL_ORIENTATION:
            flags.append("axes remapped")
        if self.calib_flags & CAL_ACCEL_OFFSETS:
            flags.append("accel offsets")
        if self.calib_flags & CAL_GYRO_CRT:
            flags.append("gyro re-trim")
        if self.calib_flags & CAL_GYRO_OFFSETS:
            flags.append("gyro offsets")
        st = "not run" if self.self_test_accel == SELF_TEST_NOT_RUN else (
            "pass" if self.self_test_accel == 0 and self.self_test_gyro == 0
            else f"FAIL (accel 0x{self.self_test_accel:02X}, gyro 0x{self.self_test_gyro:02X})")
        return (f"calibration: {', '.join(flags) or 'none'}; accuracy accel {self.accuracy_accel}/3 "
                f"gyro {self.accuracy_gyro}/3; self-test {st}; axes {list(self.orientation)}")

    @property
    def state_name(self) -> str:
        return STATES.get(self.state, f"state {self.state}")

    @property
    def stage_name(self) -> str:
        return STAGES.get(self.init_stage, f"stage {self.init_stage}")

    def summary(self) -> str:
        text = (
            f"{self.state_name}; kernel {self.kernel_version}; "
            f"accel {self.accel_rate_hz:.1f} Hz ±{self.accel_range_g} g; "
            f"gyro {self.gyro_rate_hz:.1f} Hz ±{self.gyro_range_dps} °/s; "
            f"gravity {self.gravity_rate_hz:.0f} Hz; linear {self.linear_accel_rate_hz:.0f} Hz; "
            f"sent {self.records_sent}, dropped {self.records_dropped}"
        )
        if self.version >= 3:
            who = [n for bit, n in ((USER_RECORD, "recording"), (USER_LIVE, "live")) if self.users & bit]
            text += f"; users: {', '.join(who) or 'none'}"
            if self.log_open:
                text += f"; IMU log {self.log_records} rows, {self.log_dropped} dropped"
        if self.state == 3 or self.last_result != 0 or self.sensor_error != 0:
            text += (
                f" | stage: {self.stage_name}, result {self.last_result}, "
                f"sensor error 0x{self.sensor_error:02X}, boot 0x{self.boot_status:02X}, "
                f"IDs 0x{self.product_id:02X}/0x{self.chip_id:02X}"
            )
        return text


def parse_status(payload: bytes) -> ImuStatus:
    base = list(_STATUS_V1.unpack_from(payload))
    if base[0] < 2 or len(payload) < _STATUS_V1.size + _STATUS_V2.size:
        return ImuStatus(*base)
    v2 = _STATUS_V2.unpack_from(payload, _STATUS_V1.size)
    extra = list(v2[:10]) + [tuple(v2[10:13]), tuple(v2[13:16]), tuple(v2[16:19]), tuple(v2[19:28])]
    offset = _STATUS_V1.size + _STATUS_V2.size
    if base[0] >= 3 and len(payload) >= offset + _STATUS_V3.size:
        extra += list(_STATUS_V3.unpack_from(payload, offset))
    return ImuStatus(*base, *extra)


def parse_data(payload: bytes) -> tuple[int, list[tuple[int, int, int, int, int]]]:
    """Return (sequence number, [(kind, ticks, x, y, z), ...])."""
    if len(payload) < 2:
        return None, []  # empty notification (seen once after subscribing): nothing to parse
    seq, count = payload[0], payload[1]
    count = min(count, (len(payload) - 2) // _RECORD.size)
    records = [_RECORD.unpack_from(payload, 2 + i * _RECORD.size) for i in range(count)]
    return seq, records
