import 'dart:typed_data';

import 'package:flutter_blue_plus/flutter_blue_plus.dart';

/// OpenGUT IMU service (BHI360), served next to the main service by firmware
/// with protocol v3 (Firmware/src/ble_imu.h, imu.h). Same layout as the PC
/// viewer's Software/imu_viewer/imu_protocol.py.
class ImuUuids {
  static final service = Guid('4f470101-7e2b-4c5e-9b3a-2d6f70656e47');
  static final data = Guid('4f470102-7e2b-4c5e-9b3a-2d6f70656e47');
  static final control = Guid('4f470103-7e2b-4c5e-9b3a-2d6f70656e47');
  static final status = Guid('4f470104-7e2b-4c5e-9b3a-2d6f70656e47');
}

class ImuOp {
  static const start = 0x01; // alone: the settings in config.json
  static const stop = 0x02;
}

/// Record kinds in a Data notification.
class ImuKind {
  static const accel = 0; // g = count * accel range / 32768
  static const gyro = 1; // deg/s = count * gyro range / 32768
  static const gravity = 2;
  static const linearAccel = 3; // accel with gravity removed
  static const anyMotion = 4;
  static const noMotion = 5;
  static const accuracy = 6; // x = sensor id, y = accuracy 0-3
}

/// BHI360 timestamps count in 1/64000 s.
const int kImuTicksPerSecond = 64000;

class ImuRecord {
  final int kind;
  final int ticks; // u32, wraps after about 18.6 h
  final int x, y, z;
  const ImuRecord(this.kind, this.ticks, this.x, this.y, this.z);
}

/// One Data notification: [u8 seq][u8 count] then count × [u8 kind][u32 ticks][i16 x, y, z].
class ImuPacket {
  static const recordSize = 11;

  final int seq;
  final List<ImuRecord> records;
  const ImuPacket(this.seq, this.records);

  static ImuPacket? parse(List<int> value) {
    // The board sends one empty notification right after subscribing: ignore it.
    if (value.length < 2) return null;
    final bytes = Uint8List.fromList(value);
    final data = ByteData.sublistView(bytes);
    var count = bytes[1];
    final fit = (bytes.length - 2) ~/ recordSize;
    if (count > fit) count = fit;
    final records = <ImuRecord>[
      for (var i = 0; i < count; i++)
        ImuRecord(
          bytes[2 + i * recordSize],
          data.getUint32(2 + i * recordSize + 1, Endian.little),
          data.getInt16(2 + i * recordSize + 5, Endian.little),
          data.getInt16(2 + i * recordSize + 7, Endian.little),
          data.getInt16(2 + i * recordSize + 9, Endian.little),
        ),
    ];
    return ImuPacket(bytes[0], records);
  }
}

enum ImuState {
  booting('Starting'),
  ready('Ready'),
  streaming('Streaming'),
  error('Error'),
  busy('Busy (keep still)'),
  absent('Off');

  final String label;
  const ImuState(this.label);
}

/// Decoded IMU Status characteristic (v1 30 bytes, v2 70, v3 80).
class ImuStatus {
  static const calStored = 0x01;
  static const calOrientation = 0x02;
  static const calAccelOffsets = 0x04;
  static const calGyroOffsets = 0x08;
  static const calGyroCrt = 0x10;
  static const selfTestNotRun = 0xFF;
  static const userRecord = 0x01;
  static const userLive = 0x02;

  static const _stages = {
    1: 'reset pin',
    2: 'I2C bus',
    3: 'API init',
    4: 'chip ID',
    5: 'soft reset',
    6: 'host interface',
    7: 'firmware upload',
    8: 'boot from RAM',
    9: 'kernel version',
    10: 'sensor list',
    11: 'calibration',
    12: 'done',
  };

  final int version;
  final int stateCode;
  final int initStage;
  final int lastResult;
  final int sensorError;
  final int kernelVersion;
  final int accelRangeG;
  final int gyroRangeDps;
  final double accelRateHz;
  final double gyroRateHz;
  final int recordsSent;
  final int recordsDropped;
  // v2
  final double gravityRateHz;
  final double linearAccelRateHz;
  final int accuracyAccel;
  final int accuracyGyro;
  final int selfTestAccel;
  final int selfTestGyro;
  final int calibFlags;
  // v3
  final int users;
  final bool logOpen;
  final int logRecords;
  final int logDropped;

  const ImuStatus({
    required this.version,
    required this.stateCode,
    required this.initStage,
    required this.lastResult,
    required this.sensorError,
    required this.kernelVersion,
    required this.accelRangeG,
    required this.gyroRangeDps,
    required this.accelRateHz,
    required this.gyroRateHz,
    required this.recordsSent,
    required this.recordsDropped,
    this.gravityRateHz = 0,
    this.linearAccelRateHz = 0,
    this.accuracyAccel = 0,
    this.accuracyGyro = 0,
    this.selfTestAccel = selfTestNotRun,
    this.selfTestGyro = selfTestNotRun,
    this.calibFlags = 0,
    this.users = 0,
    this.logOpen = false,
    this.logRecords = 0,
    this.logDropped = 0,
  });

  static ImuStatus? parse(List<int> value) {
    if (value.length < 30) return null;
    final bytes = Uint8List.fromList(value);
    final d = ByteData.sublistView(bytes);
    final version = bytes[0];
    final v2 = version >= 2 && bytes.length >= 70;
    final v3 = version >= 3 && bytes.length >= 80;
    return ImuStatus(
      version: version,
      stateCode: bytes[1],
      initStage: bytes[2],
      lastResult: d.getInt8(3),
      sensorError: bytes[4],
      kernelVersion: d.getUint16(8, Endian.little),
      accelRangeG: d.getUint16(10, Endian.little),
      gyroRangeDps: d.getUint16(12, Endian.little),
      accelRateHz: d.getFloat32(14, Endian.little),
      gyroRateHz: d.getFloat32(18, Endian.little),
      recordsSent: d.getUint32(22, Endian.little),
      recordsDropped: d.getUint32(26, Endian.little),
      gravityRateHz: v2 ? d.getFloat32(30, Endian.little) : 0,
      linearAccelRateHz: v2 ? d.getFloat32(34, Endian.little) : 0,
      accuracyAccel: v2 ? bytes[38] : 0,
      accuracyGyro: v2 ? bytes[39] : 0,
      selfTestAccel: v2 ? bytes[42] : selfTestNotRun,
      selfTestGyro: v2 ? bytes[43] : selfTestNotRun,
      calibFlags: v2 ? bytes[44] : 0,
      users: v3 ? bytes[70] : 0,
      logOpen: v3 && bytes[71] != 0,
      logRecords: v3 ? d.getUint32(72, Endian.little) : 0,
      logDropped: v3 ? d.getUint32(76, Endian.little) : 0,
    );
  }

  ImuState get state =>
      stateCode < ImuState.values.length ? ImuState.values[stateCode] : ImuState.error;

  bool get recordingUser => users & userRecord != 0;
  bool get liveUser => users & userLive != 0;

  String get stageName => _stages[initStage] ?? 'stage $initStage';

  bool get selfTestRun => selfTestAccel != selfTestNotRun;
  bool get selfTestPassed => selfTestAccel == 0 && selfTestGyro == 0;

  String get calibrationText {
    final parts = <String>[
      if (calibFlags & calStored != 0) 'stored',
      if (calibFlags & calOrientation != 0) 'axes remapped',
      if (calibFlags & calAccelOffsets != 0) 'accel offsets',
      if (calibFlags & calGyroCrt != 0) 'gyro re-trim',
      if (calibFlags & calGyroOffsets != 0) 'gyro offsets',
    ];
    return parts.isEmpty ? 'none' : parts.join(', ');
  }
}

/// Rolling buffer of one xyz sensor, indexed by the BHI360 timestamp so lost
/// packets leave a true gap instead of squashing the time axis.
class ImuTrace {
  static const capacity = 4096; // 10 s at 400 Hz

  final Uint32List ticks = Uint32List(capacity);
  final Int16List x = Int16List(capacity);
  final Int16List y = Int16List(capacity);
  final Int16List z = Int16List(capacity);
  int _write = 0;
  int length = 0;

  void clear() {
    _write = 0;
    length = 0;
  }

  void add(ImuRecord r) {
    ticks[_write] = r.ticks;
    x[_write] = r.x;
    y[_write] = r.y;
    z[_write] = r.z;
    _write = (_write + 1) % capacity;
    if (length < capacity) length++;
  }

  /// Index of the [i]-th sample, 0 = oldest.
  int indexOf(int i) => (_write - length + i + capacity) % capacity;

  int? get latestTicks => length == 0 ? null : ticks[indexOf(length - 1)];

  /// Ticks from sample [i] to the newest sample (u32 wrap-safe).
  int age(int i) => (ticks[indexOf(length - 1)] - ticks[indexOf(i)]) & 0xFFFFFFFF;

  /// Mean of each axis over the newest [seconds], in counts.
  List<double>? mean(double seconds) {
    if (length == 0) return null;
    final window = (seconds * kImuTicksPerSecond).round();
    var sx = 0.0, sy = 0.0, sz = 0.0;
    var n = 0;
    for (var i = length - 1; i >= 0 && age(i) <= window; i--) {
      final k = indexOf(i);
      sx += x[k];
      sy += y[k];
      sz += z[k];
      n++;
    }
    return [sx / n, sy / n, sz / n];
  }
}

/// Everything the IMU tab draws, fed from Data notifications.
class ImuBuffer {
  final ImuTrace accel = ImuTrace();
  final ImuTrace gyro = ImuTrace();
  final ImuTrace linearAccel = ImuTrace();

  int version = 0;
  int receivedRecords = 0;
  int receivedPackets = 0;
  int lostPackets = 0;
  int? _expectedSeq;
  String? lastMotion; // 'moving' / 'still'

  void clear() {
    accel.clear();
    gyro.clear();
    linearAccel.clear();
    receivedRecords = 0;
    receivedPackets = 0;
    lostPackets = 0;
    _expectedSeq = null;
    lastMotion = null;
    version++;
  }

  void addPacket(ImuPacket packet) {
    final expected = _expectedSeq;
    if (packet.seq == 0) {
      // The board restarts the sequence when a live view starts.
      _expectedSeq = null;
    } else if (expected != null && packet.seq != expected) {
      lostPackets += (packet.seq - expected) & 0xFF;
    }
    _expectedSeq = (packet.seq + 1) & 0xFF;
    receivedPackets++;

    for (final r in packet.records) {
      switch (r.kind) {
        case ImuKind.accel:
          accel.add(r);
        case ImuKind.gyro:
          gyro.add(r);
        case ImuKind.linearAccel:
          linearAccel.add(r);
        case ImuKind.anyMotion:
          lastMotion = 'moving';
        case ImuKind.noMotion:
          lastMotion = 'still';
      }
    }
    receivedRecords += packet.records.length;
    version++;
  }
}
