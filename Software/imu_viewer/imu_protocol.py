"""BLE protocol of the OpenGUT IMU test firmware (Firmware/tests/imu).

Keep in step with Firmware/tests/imu/src/imu_ble.h and imu.h.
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

DEVICE_NAME_PREFIX = "OpenGUT-IMU"

KIND_ACCEL = 0
KIND_GYRO = 1

TICKS_PER_SECOND = 64000.0  # BHI360 timestamp unit: 15.625 us

OP_START = 0x01
OP_STOP = 0x02
OP_REINIT = 0x03

RATES_HZ = (25, 50, 100, 200, 400)
ACCEL_RANGES_G = (2, 4, 8, 16)
GYRO_RANGES_DPS = (125, 250, 500, 1000, 2000)

STATES = {0: "booting", 1: "ready", 2: "streaming", 3: "error"}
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
    11: "done",
}

_RECORD = struct.Struct("<BIhhh")
_STATUS = struct.Struct("<BBBbBBBBHHHffII")


def start_command(rate_hz: int, accel_range_g: int, gyro_range_dps: int) -> bytes:
    return struct.pack("<BHHH", OP_START, rate_hz, accel_range_g, gyro_range_dps)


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
            f"sent {self.records_sent}, dropped {self.records_dropped}"
        )
        if self.state == 3 or self.last_result != 0 or self.sensor_error != 0:
            text += (
                f" | stage: {self.stage_name}, result {self.last_result}, "
                f"sensor error 0x{self.sensor_error:02X}, boot 0x{self.boot_status:02X}, "
                f"IDs 0x{self.product_id:02X}/0x{self.chip_id:02X}"
            )
        return text


def parse_status(payload: bytes) -> ImuStatus:
    return ImuStatus(*_STATUS.unpack_from(payload))


def parse_data(payload: bytes) -> tuple[int, list[tuple[int, int, int, int, int]]]:
    """Return (sequence number, [(kind, ticks, x, y, z), ...])."""
    seq, count = payload[0], payload[1]
    records = [_RECORD.unpack_from(payload, 2 + i * _RECORD.size) for i in range(count)]
    return seq, records
