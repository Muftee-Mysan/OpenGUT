"""Calibration and acceptance checks for the BHI360 (used by the GUI wizard and --test).

All inputs are in physical units: accelerometer / gravity in g, gyroscope in deg/s.
Axes are the device axes after the remap: z points out of the skin.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

# Pass limits
STILL_ACCEL_STD_G = 0.005        # accelerometer noise at rest, per axis
STILL_GYRO_BIAS_DPS = 0.3        # gyroscope mean at rest, per axis
STILL_GYRO_STD_DPS = 0.2         # gyroscope noise at rest, per axis
GRAVITY_MAGNITUDE_TOL_G = 0.02   # |a| at rest = 1 g within this
GRAVITY_VS_ACCEL_TOL_G = 0.02    # gravity vector vs accelerometer at rest
OFFSET_LIMIT_G = 0.020           # six-position offset per axis
SCALE_TOL = 0.02                 # six-position scale error per axis (2 %)
TILT_LIMIT_DEG = 15.0            # off-axis tilt allowed when a face is "up"
ROTATION_TOL = 0.05              # integrated gyro vs 90 deg (5 %)
STABLE_STD_G = 0.01              # "holding still" threshold for auto-capture

# Six positions: device axis that should point up, and its sign
POSITIONS = (
    ("+z", "out-of-skin side UP (skin side down on the table)", np.array([0.0, 0.0, 1.0])),
    ("-z", "out-of-skin side DOWN (skin side up)", np.array([0.0, 0.0, -1.0])),
    ("+x", "+X axis pointing UP (stand the device on one edge)", np.array([1.0, 0.0, 0.0])),
    ("-x", "+X axis pointing DOWN (the opposite edge)", np.array([-1.0, 0.0, 0.0])),
    ("+y", "+Y axis pointing UP (stand it on another edge)", np.array([0.0, 1.0, 0.0])),
    ("-y", "+Y axis pointing DOWN (the opposite edge)", np.array([0.0, -1.0, 0.0])),
)


@dataclass
class Check:
    name: str
    value: float
    limit: float
    unit: str
    passed: bool

    def text(self) -> str:
        return f"{'PASS' if self.passed else 'FAIL'}  {self.name}: {self.value:.4g} {self.unit} (limit {self.limit:g})"


@dataclass
class Report:
    test: str
    checks: list[Check] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def add(self, name: str, value: float, limit: float, unit: str, smaller_is_better: bool = True):
        ok = (abs(value) <= limit) if smaller_is_better else (value >= limit)
        self.checks.append(Check(name, float(value), float(limit), unit, bool(ok)))

    def text(self) -> str:
        head = f"{self.test}: {'PASS' if self.passed else 'FAIL'}"
        return "\n".join([head] + ["  " + c.text() for c in self.checks])

    def to_dict(self) -> dict:
        return {"test": self.test, "passed": self.passed, "checks": [asdict(c) for c in self.checks], "data": self.data}


def still_check(accel: np.ndarray, gyro: np.ndarray, gravity: np.ndarray | None = None) -> Report:
    """accel, gyro, gravity: (N, 3) arrays recorded while the device lies still."""
    r = Report("still")
    a_mean, a_std = accel.mean(axis=0), accel.std(axis=0)
    g_mean, g_std = gyro.mean(axis=0), gyro.std(axis=0)
    magnitude = float(np.linalg.norm(a_mean))
    for i, axis in enumerate("xyz"):
        r.add(f"accel noise {axis}", a_std[i], STILL_ACCEL_STD_G, "g")
    for i, axis in enumerate("xyz"):
        r.add(f"gyro bias {axis}", g_mean[i], STILL_GYRO_BIAS_DPS, "°/s")
        r.add(f"gyro noise {axis}", g_std[i], STILL_GYRO_STD_DPS, "°/s")
    r.add("|a| - 1 g", magnitude - 1.0, GRAVITY_MAGNITUDE_TOL_G, "g")
    if gravity is not None and len(gravity):
        diff = float(np.linalg.norm(gravity.mean(axis=0) - a_mean))
        r.add("gravity vector vs accel", diff, GRAVITY_VS_ACCEL_TOL_G, "g")
    r.data = {
        "accel_mean_g": a_mean.tolist(), "accel_std_g": a_std.tolist(),
        "gyro_mean_dps": g_mean.tolist(), "gyro_std_dps": g_std.tolist(),
        "samples": int(len(accel)),
    }
    return r


def capture_is_stable(accel: np.ndarray) -> bool:
    return len(accel) > 10 and bool(np.all(accel.std(axis=0) < STABLE_STD_G))


def six_position_check(captures: dict[str, np.ndarray]) -> Report:
    """captures: position key ("+z", ...) -> mean accelerometer vector (g) in that position."""
    r = Report("six-position")
    for key, _, expected in POSITIONS:
        if key not in captures:
            continue
        v = np.asarray(captures[key], dtype=float)
        tilt = np.degrees(np.arccos(np.clip(np.dot(v, expected) / np.linalg.norm(v), -1.0, 1.0)))
        r.add(f"{key} |a| - 1 g", np.linalg.norm(v) - 1.0, GRAVITY_MAGNITUDE_TOL_G, "g")
        r.add(f"{key} tilt from expected axis", tilt, TILT_LIMIT_DEG, "°")
    offsets, scales = [], []
    for i, axis in enumerate("xyz"):
        up, down = captures.get(f"+{axis}"), captures.get(f"-{axis}")
        if up is None or down is None:
            offsets.append(None)
            scales.append(None)
            continue
        offset = (up[i] + down[i]) / 2.0
        scale = (up[i] - down[i]) / 2.0
        offsets.append(float(offset))
        scales.append(float(scale))
        r.add(f"offset {axis}", offset, OFFSET_LIMIT_G, "g")
        r.add(f"scale error {axis}", scale - 1.0, SCALE_TOL, "")
    r.data = {"captures_g": {k: np.asarray(v).tolist() for k, v in captures.items()},
              "offset_g": offsets, "scale": scales}
    return r


def rotation_check(t: np.ndarray, gz: np.ndarray, expected_deg: float = 90.0) -> Report:
    """Integrate gz (deg/s) over the test window; the device turned by expected_deg about z."""
    r = Report("rotation about z")
    if len(t) < 2:
        r.add("samples", 0, 2, "", smaller_is_better=False)
        return r
    angle = float(np.trapezoid(gz, t)) if hasattr(np, "trapezoid") else float(np.trapz(gz, t))
    r.add("|angle| error", (abs(angle) - expected_deg) / expected_deg, ROTATION_TOL, "")
    r.data = {"angle_deg": angle, "duration_s": float(t[-1] - t[0])}
    return r


def axis_remap_from_gravity(gravity_now: np.ndarray, current: np.ndarray) -> np.ndarray:
    """New remap matrix so that the axis pointing up now becomes +z (out of skin).

    gravity_now: mean accelerometer (g) in the current output frame, with the device
    lying skin side DOWN (so the out-of-skin direction points up).
    current: active 3x3 remap (output = current @ chip).
    Returns M (3x3, entries -1/0/1, det +1) with output = M @ chip.
    """
    g = np.asarray(gravity_now, dtype=float)
    k = int(np.argmax(np.abs(g)))
    s = 1.0 if g[k] > 0 else -1.0
    z = np.zeros(3)
    z[k] = s
    x = np.zeros(3)
    x[(k + 1) % 3] = 1.0
    y = np.cross(z, x)
    r = np.vstack([x, y, z])  # rows: new axes in the current frame
    m = np.rint(r @ np.asarray(current, dtype=float).reshape(3, 3)).astype(int)
    assert round(np.linalg.det(m)) == 1
    return m
