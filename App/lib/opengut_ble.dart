import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

import 'bs_analysis.dart';
import 'imu.dart';
import 'smp.dart';

/// OpenGUT Bluetooth protocol (see Firmware/README.md, "Bluetooth Live Stream").
class OpenGutUuids {
  static final service = Guid('4f470001-7e2b-4c5e-9b3a-2d6f70656e47');
  static final audio = Guid('4f470002-7e2b-4c5e-9b3a-2d6f70656e47');
  static final control = Guid('4f470003-7e2b-4c5e-9b3a-2d6f70656e47');
  static final status = Guid('4f470004-7e2b-4c5e-9b3a-2d6f70656e47');
  static final response = Guid('4f470005-7e2b-4c5e-9b3a-2d6f70656e47');
  static final audioIn = Guid('4f470006-7e2b-4c5e-9b3a-2d6f70656e47');

  // Standard Device Information service (firmware 2.0.0+).
  static final deviceInfo = Guid('180a');
  static final firmwareRevision = Guid('2a26');
  static final modelNumber = Guid('2a24');
}

/// Phone -> actuator stream format (Firmware/src/phone_stream.h).
const int kPhoneStreamSampleRate = 8000;

const int kStreamSampleRate = 4000;

/// Board modes, same numbering as the firmware and the LEDs (LED1-3).
enum BoardMode {
  record('Record', 'Mics → SD card'),
  loopback('Loopback', 'Mics → actuator, live'),
  playback('Playback', 'SD file → actuator');

  final String label;
  final String description;
  const BoardMode(this.label, this.description);
}

class _Op {
  static const streamStart = 0x01;
  static const streamStop = 0x02;
  static const selectMode = 0x10;
  static const startMode = 0x11;
  static const stopMode = 0x12;
  static const listFiles = 0x20;
  static const selectFile = 0x21;
  static const readFile = 0x22; // [u32 offset][name] -> data replies, then [u32 size][u32 sent]
  static const cancelFile = 0x23;
  static const fileSize = 0x24; // [name] -> [u32 size]
  static const analyzeFile = 0x25; // [name] -> progress and events, then a summary
  static const phoneStart = 0x30;
  static const phoneCredits = 0x31;
  static const phoneEnd = 0x32;
  static const setTime = 0x40;
}

/// Reply to a phone-stream start: how many packets may be sent, and how big.
class PhoneStreamGrant {
  final int credits;
  final int framesPerPacket;
  const PhoneStreamGrant(this.credits, this.framesPerPacket);
}

/// Credits handed back by the board as it plays, plus its underrun count.
class PhoneCredits {
  final int credits;
  final int underruns;
  const PhoneCredits(this.credits, this.underruns);
}

/// A command the board refused; [code] is a negative errno from the firmware.
class OpenGutException implements Exception {
  final int code;
  OpenGutException(this.code);

  @override
  String toString() => switch (code) {
        -16 => 'The board is busy: stop the running mode first.',
        -2 => 'File not found on the SD card.',
        -4 => 'Cancelled.',
        -5 => 'SD card read error: the file is damaged on the card from this point.',
        -22 => 'Invalid request.',
        -13 => 'Turn on the stream notifications first.',
        -134 => 'Only .wav files can be played.',
        -122 => 'The Bluetooth link is too small for phone audio: disconnect and connect again.',
        -128 => 'SD card error: is a card inserted?',
        _ => 'The board reported error $code.',
      };
}

/// Decoded Status characteristic (16 bytes in protocol v1, more in v2; v3 adds the IMU flags).
class OpenGutStatus {
  final int version;
  final bool streaming;
  final bool recording;
  final bool loopback;
  final bool modeRunning;
  final bool phoneStream;
  final bool imuPresent; // v3: the board has an IMU and config.json leaves it on
  final bool imuLogging; // v3: the current recording has an _imu.csv
  final bool updating; // 2.0.0+: a firmware upload is running
  final int selectedMode;
  final int channels;
  final int streamRate;
  final int captureRate;
  final int sentPackets;
  final int droppedPackets;
  final int modeElapsedMs;
  final int lastResult;
  final double playbackProgress; // 0.0-1.0
  final String playbackFile;

  const OpenGutStatus({
    required this.version,
    required this.streaming,
    required this.recording,
    required this.loopback,
    required this.modeRunning,
    this.phoneStream = false,
    this.imuPresent = false,
    this.imuLogging = false,
    this.updating = false,
    required this.selectedMode,
    required this.channels,
    required this.streamRate,
    required this.captureRate,
    required this.sentPackets,
    required this.droppedPackets,
    this.modeElapsedMs = 0,
    this.lastResult = 0,
    this.playbackProgress = 0,
    this.playbackFile = '',
  });

  static OpenGutStatus? parse(List<int> value) {
    if (value.length < 16) {
      return null;
    }

    final bytes = Uint8List.fromList(value);
    final data = ByteData.sublistView(bytes);
    final flags = data.getUint8(1);
    var elapsed = 0;
    var lastResult = 0;
    var progress = 0.0;
    var file = '';

    if (bytes.length >= 24) {
      elapsed = data.getUint32(16, Endian.little);
      lastResult = data.getInt8(20);
      progress = data.getUint16(21, Endian.little) / 1000.0;
      final nameLength = data.getUint8(23);
      if (bytes.length >= 24 + nameLength) {
        file = utf8.decode(bytes.sublist(24, 24 + nameLength), allowMalformed: true);
      }
    }

    return OpenGutStatus(
      version: data.getUint8(0),
      streaming: flags & 0x01 != 0,
      recording: flags & 0x02 != 0,
      loopback: flags & 0x04 != 0,
      modeRunning: flags & 0x08 != 0,
      phoneStream: flags & 0x10 != 0,
      imuPresent: flags & 0x20 != 0,
      imuLogging: flags & 0x40 != 0,
      updating: flags & 0x80 != 0,
      selectedMode: data.getUint8(2),
      channels: data.getUint8(3),
      streamRate: data.getUint16(4, Endian.little),
      captureRate: data.getUint16(6, Endian.little),
      sentPackets: data.getUint32(8, Endian.little),
      droppedPackets: data.getUint32(12, Endian.little),
      modeElapsedMs: elapsed,
      lastResult: lastResult,
      playbackProgress: progress,
      playbackFile: file,
    );
  }

  BoardMode? get mode =>
      selectedMode < BoardMode.values.length ? BoardMode.values[selectedMode] : null;

  String get modeName => mode?.label ?? '?';
}

/// One Audio notification: [u32 first_frame][int16 L, int16 R]...
class AudioPacket {
  final int firstFrame;
  final Int16List interleaved; // L, R, L, R, ...

  AudioPacket(this.firstFrame, this.interleaved);

  int get frameCount => interleaved.length ~/ 2;

  static AudioPacket? parse(List<int> value) {
    if (value.length < 8) {
      return null;
    }

    final bytes = Uint8List.fromList(value);
    final data = ByteData.sublistView(bytes);
    final frames = (bytes.length - 4) ~/ 4;
    final samples = Int16List(frames * 2);
    for (var i = 0; i < samples.length; i++) {
      samples[i] = data.getInt16(4 + i * 2, Endian.little);
    }

    return AudioPacket(data.getUint32(0, Endian.little), samples);
  }
}

/// One Response notification: [u8 opcode][u8 request id][i8 result][payload].
class OpenGutResponse {
  static const resultEntry = 1;

  final int opcode;
  final int requestId;
  final int result;
  final Uint8List payload;

  OpenGutResponse(this.opcode, this.requestId, this.result, this.payload);

  static OpenGutResponse? parse(List<int> value) {
    if (value.length < 3) {
      return null;
    }

    final bytes = Uint8List.fromList(value);
    return OpenGutResponse(bytes[0], bytes[1], bytes[2].toSigned(8), bytes.sublist(3));
  }
}

/// A WAV file on the board's SD card.
class SdFile {
  /// Recordings are in this folder; playback stimuli sit in the card root.
  static const recordingFolder = 'REC/';

  final String name; // path relative to the card root, e.g. "REC/rec0042_2026-10-12_14-30-05.wav"
  final int size;

  const SdFile(this.name, this.size);

  bool get isRecording => name.startsWith(recordingFolder);

  String get displayName => isRecording ? name.substring(recordingFolder.length) : name;

  String get sizeLabel {
    if (size >= 1024 * 1024) return '${(size / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(size / 1024).toStringAsFixed(0)} kB';
  }
}

/// A connected OpenGUT board: link setup, commands and data callbacks.
class OpenGutConnection {
  static const _responseTimeout = Duration(seconds: 8);

  final BluetoothDevice device;
  final void Function(AudioPacket packet) onAudio;
  final void Function(OpenGutStatus status) onStatus;
  final void Function(ImuPacket packet)? onImuPacket;
  final void Function(ImuStatus status)? onImuStatus;

  late BluetoothCharacteristic _audio;
  late BluetoothCharacteristic _control;
  late BluetoothCharacteristic _status;
  late BluetoothCharacteristic _response;
  late BluetoothCharacteristic _audioIn;
  BluetoothCharacteristic? _imuControl; // null: firmware without the IMU service
  List<BluetoothService> _services = const [];
  SmpClient? _smp;
  final _responses = StreamController<OpenGutResponse>.broadcast();
  int _nextRequestId = 1;
  int mtu = 23;

  /// From the Device Information service; null on firmware before 2.0.0.
  String? firmwareVersion;
  String? boardModel;

  OpenGutConnection(this.device,
      {required this.onAudio, required this.onStatus, this.onImuPacket, this.onImuStatus});

  /// The firmware serves the IMU service (v3 and later; the IMU itself may still be off).
  bool get hasImu => _imuControl != null;

  /// The firmware can be updated over Bluetooth (2.0.0 and later).
  bool get hasSmp => _services.any((s) => s.uuid == smpServiceUuid);

  /// SMP client for firmware updates, opened on first use.
  Future<SmpClient> openSmp() async => _smp ??= await SmpClient.open(_services, mtu);

  Future<void> connect() async {
    // FlutterBluePlus is free for personal, nonprofit and educational use (FYP).
    await device.connect(
      license: License.nonprofit,
      timeout: const Duration(seconds: 15),
      mtu: 247, // matches the firmware: 60 stereo frames per packet
    );
    // A browser negotiates the MTU itself and does not report it (the plugin
    // says 23). Chrome settles on 247 or more with this board; the SMP
    // client steps down if a write turns out to be too long.
    mtu = kIsWeb ? 247 : device.mtuNow;

    // Faster link: short connection interval and the 2M PHY. Both are requests.
    try {
      await device.requestConnectionPriority(connectionPriorityRequest: ConnectionPriority.high);
    } catch (_) {}
    try {
      await device.setPreferredPhy(
        txPhy: Phy.le2m.mask,
        rxPhy: Phy.le2m.mask,
        option: PhyCoding.noPreferred,
      );
    } catch (_) {}

    final services = await device.discoverServices();
    _services = services;
    final service = services.firstWhere(
      (s) => s.uuid == OpenGutUuids.service,
      orElse: () => throw StateError('This device has no OpenGUT service'),
    );
    BluetoothCharacteristic find(Guid uuid) => service.characteristics.firstWhere(
          (c) => c.uuid == uuid,
          orElse: () => throw StateError('OpenGUT characteristic $uuid missing: update the firmware'),
        );
    _audio = find(OpenGutUuids.audio);
    _control = find(OpenGutUuids.control);
    _status = find(OpenGutUuids.status);
    _response = find(OpenGutUuids.response);
    _audioIn = find(OpenGutUuids.audioIn);

    device.cancelWhenDisconnected(_audio.onValueReceived.listen((value) {
      final packet = AudioPacket.parse(value);
      if (packet != null) onAudio(packet);
    }));
    device.cancelWhenDisconnected(_status.onValueReceived.listen((value) {
      final status = OpenGutStatus.parse(value);
      if (status != null) onStatus(status);
    }));
    device.cancelWhenDisconnected(_response.onValueReceived.listen((value) {
      final response = OpenGutResponse.parse(value);
      if (response != null) _responses.add(response);
    }));

    await _response.setNotifyValue(true);
    await _status.setNotifyValue(true);
    await _audio.setNotifyValue(true);
    final status = OpenGutStatus.parse(await _status.read());
    if (status != null) onStatus(status);

    await _connectImu(services);
    await _readDeviceInfo(services);

    // The board has no clock: give it the phone's, so recordings get date/time names.
    try {
      await setClock(DateTime.now());
    } catch (_) {
      // Older firmware without SET_TIME: recordings are just numbered.
    }
  }

  Future<void> _connectImu(List<BluetoothService> services) async {
    final service = services.where((s) => s.uuid == ImuUuids.service).firstOrNull;
    if (service == null) return; // older firmware
    BluetoothCharacteristic? find(Guid uuid) =>
        service.characteristics.where((c) => c.uuid == uuid).firstOrNull;
    final data = find(ImuUuids.data);
    final control = find(ImuUuids.control);
    final status = find(ImuUuids.status);
    if (data == null || control == null || status == null) return;

    try {
      device.cancelWhenDisconnected(data.onValueReceived.listen((value) {
        final packet = ImuPacket.parse(value);
        if (packet != null) onImuPacket?.call(packet);
      }));
      device.cancelWhenDisconnected(status.onValueReceived.listen((value) {
        final parsed = ImuStatus.parse(value);
        if (parsed != null) onImuStatus?.call(parsed);
      }));
      await status.setNotifyValue(true);
      await data.setNotifyValue(true);
      final first = ImuStatus.parse(await status.read());
      if (first != null) onImuStatus?.call(first);
      _imuControl = control;
    } catch (_) {
      // The audio side works without the IMU: leave the IMU tab out.
    }
  }

  Future<void> _readDeviceInfo(List<BluetoothService> services) async {
    final service = services.where((s) => s.uuid == OpenGutUuids.deviceInfo).firstOrNull;
    if (service == null) return; // firmware before 2.0.0
    Future<String?> read(Guid uuid) async {
      final c = service.characteristics.where((c) => c.uuid == uuid).firstOrNull;
      if (c == null) return null;
      try {
        return utf8.decode(await c.read(), allowMalformed: true);
      } catch (_) {
        return null;
      }
    }

    firmwareVersion = await read(OpenGutUuids.firmwareRevision);
    boardModel = await read(OpenGutUuids.modelNumber);
  }

  Future<void> _imuWrite(List<int> value) async {
    final control = _imuControl;
    if (control == null) throw StateError('This firmware has no IMU service');
    try {
      await control.write(value);
    } on FlutterBluePlusException catch (e) {
      throw StateError(switch (e.code) {
        0x06 => 'The board has no working IMU.',
        0x13 => 'The board refused these IMU settings.',
        _ => 'IMU command failed (${e.description ?? e.code}).',
      });
    }
  }

  /// IMU live view with the settings in config.json. Works during a recording too.
  Future<void> startImuLive() => _imuWrite([ImuOp.start]);

  Future<void> stopImuLive() => _imuWrite([ImuOp.stop]);

  Future<void> setClock(DateTime now) {
    final args = ByteData(10)
      ..setInt64(0, now.millisecondsSinceEpoch ~/ 1000, Endian.little)
      ..setInt16(8, now.timeZoneOffset.inMinutes, Endian.little);
    return _command(_Op.setTime, args.buffer.asUint8List());
  }

  /// Sends [opcode][request id][args] and returns every reply until the final one.
  Future<List<OpenGutResponse>> _command(int opcode, [List<int> args = const []]) async {
    final requestId = _nextRequestId;
    _nextRequestId = _nextRequestId % 255 + 1;

    final replies = <OpenGutResponse>[];
    final done = Completer<List<OpenGutResponse>>();
    final sub = _responses.stream
        .where((r) => r.opcode == opcode && r.requestId == requestId)
        .listen((r) {
      if (r.result == OpenGutResponse.resultEntry) {
        replies.add(r);
      } else if (r.result < 0) {
        if (!done.isCompleted) done.completeError(OpenGutException(r.result));
      } else {
        replies.add(r);
        if (!done.isCompleted) done.complete(replies);
      }
    });

    try {
      await _control.write([opcode, requestId, ...args]);
      return await done.future.timeout(_responseTimeout);
    } finally {
      await sub.cancel();
    }
  }

  Future<void> startStream() => _command(_Op.streamStart);

  Future<void> stopStream() => _command(_Op.streamStop);

  Future<void> selectMode(BoardMode mode) => _command(_Op.selectMode, [mode.index]);

  Future<void> startMode() => _command(_Op.startMode);

  Future<void> stopMode() => _command(_Op.stopMode);

  Future<void> selectFile(String name) => _command(_Op.selectFile, utf8.encode(name));

  Future<List<SdFile>> listFiles() async {
    final replies = await _command(_Op.listFiles);
    final files = <SdFile>[];
    for (final r in replies.where((r) => r.result == OpenGutResponse.resultEntry)) {
      if (r.payload.length < 6) continue;
      final data = ByteData.sublistView(r.payload);
      files.add(SdFile(
        utf8.decode(r.payload.sublist(6), allowMalformed: true),
        data.getUint32(2, Endian.little),
      ));
    }
    // Stimuli first, then recordings, newest recording first.
    files.sort((a, b) {
      if (a.isRecording != b.isRecording) return a.isRecording ? 1 : -1;
      final order = a.name.toLowerCase().compareTo(b.name.toLowerCase());
      return a.isRecording ? -order : order;
    });
    return files;
  }

  /// Size of a file on the card, or null if it isn't there.
  Future<int?> fileSize(String name) async {
    try {
      final replies = await _command(_Op.fileSize, utf8.encode(name));
      final payload = replies.last.payload;
      if (payload.length < 4) throw StateError('Unexpected file size reply');
      return ByteData.sublistView(payload).getUint32(0, Endian.little);
    } on OpenGutException catch (e) {
      if (e.code == -2) return null;
      rethrow;
    }
  }

  /// Downloads [name] from byte [offset]; [onData] gets each piece in order.
  /// Ends when the whole file has arrived. Throws [OpenGutException] when the
  /// board stops it (-16: a mode started, -4: cancelled, -5: card error).
  Future<void> readFile(String name, int offset, void Function(Uint8List data) onData) async {
    final requestId = _nextRequestId;
    _nextRequestId = _nextRequestId % 255 + 1;
    var expected = offset;
    final done = Completer<void>();
    Timer? watchdog;

    void fail(Object error) {
      if (!done.isCompleted) done.completeError(error);
    }

    void kick() {
      watchdog?.cancel();
      watchdog = Timer(const Duration(seconds: 8),
          () => fail(TimeoutException('The board stopped sending the file.')));
    }

    final sub = _responses.stream
        .where((r) => r.opcode == _Op.readFile && r.requestId == requestId)
        .listen((r) {
      kick();
      if (r.result == OpenGutResponse.resultEntry) {
        if (r.payload.length < 4) return;
        final at = ByteData.sublistView(r.payload).getUint32(0, Endian.little);
        if (at != expected) {
          fail(StateError('Lost part of the file at byte $expected.'));
          return;
        }
        final data = Uint8List.sublistView(r.payload, 4);
        expected += data.length;
        onData(data);
      } else if (r.result < 0) {
        fail(OpenGutException(r.result));
      } else {
        final size = r.payload.length >= 4
            ? ByteData.sublistView(r.payload).getUint32(0, Endian.little)
            : expected;
        if (expected != size) {
          fail(StateError('The file ended early ($expected of $size bytes).'));
        } else if (!done.isCompleted) {
          done.complete();
        }
      }
    });

    try {
      final args = ByteData(4)..setUint32(0, offset, Endian.little);
      kick();
      await _control.write([_Op.readFile, requestId, ...args.buffer.asUint8List(), ...utf8.encode(name)]);
      await done.future;
    } finally {
      watchdog?.cancel();
      await sub.cancel();
    }
  }

  /// Runs the board's bowel-sound analysis on recording [name]. [onProgress]
  /// gets (ms analysed, total ms) about twice a second, [onEvent] each event.
  /// Throws [OpenGutException] when the board stops it (-16: a mode started,
  /// -4: cancelled, -22: not a WAV it can read).
  Future<BsSummary> analyzeFile(String name,
      {void Function(int doneMs, int totalMs)? onProgress, void Function(BsEvent event)? onEvent}) async {
    final requestId = _nextRequestId;
    _nextRequestId = _nextRequestId % 255 + 1;
    final done = Completer<BsSummary>();
    Timer? watchdog;

    void fail(Object error) {
      if (!done.isCompleted) done.completeError(error);
    }

    void kick() {
      watchdog?.cancel();
      watchdog = Timer(const Duration(seconds: 8),
          () => fail(TimeoutException('The board stopped answering.')));
    }

    final sub = _responses.stream
        .where((r) => r.opcode == _Op.analyzeFile && r.requestId == requestId)
        .listen((r) {
      kick();
      if (r.result == OpenGutResponse.resultEntry) {
        if (r.payload.isEmpty) return;
        if (r.payload[0] == 0 && r.payload.length >= 9) {
          final v = ByteData.sublistView(r.payload);
          onProgress?.call(v.getUint32(1, Endian.little), v.getUint32(5, Endian.little));
        } else if (r.payload[0] == 1) {
          final event = BsEvent.parse(Uint8List.sublistView(r.payload, 1));
          if (event != null) onEvent?.call(event);
        }
      } else if (r.result < 0) {
        fail(OpenGutException(r.result));
      } else {
        final summary = BsSummary.parse(r.payload);
        if (summary == null) {
          fail(StateError('Unexpected analysis reply'));
        } else if (!done.isCompleted) {
          done.complete(summary);
        }
      }
    });

    try {
      kick();
      await _control.write([_Op.analyzeFile, requestId, ...utf8.encode(name)]);
      return await done.future;
    } finally {
      watchdog?.cancel();
      await sub.cancel();
    }
  }

  Future<void> cancelFile() => _command(_Op.cancelFile);

  /// Credits pushed by the board while it plays phone audio.
  Stream<PhoneCredits> get phoneCredits => _responses.stream
      .where((r) => r.opcode == _Op.phoneCredits && r.payload.length >= 4)
      .map((r) {
        final data = ByteData.sublistView(r.payload);
        return PhoneCredits(data.getUint16(0, Endian.little), data.getUint16(2, Endian.little));
      });

  /// Puts the board in phone playback; returns the initial credits and packet size.
  Future<PhoneStreamGrant> startPhoneStream() async {
    final replies = await _command(_Op.phoneStart);
    final payload = replies.last.payload;
    if (payload.length < 4) throw StateError('Unexpected phone stream reply');
    final data = ByteData.sublistView(payload);
    return PhoneStreamGrant(data.getUint16(0, Endian.little), data.getUint16(2, Endian.little));
  }

  Future<void> sendPhonePacket(Uint8List packet) => _audioIn.write(packet, withoutResponse: true);

  /// Everything has been sent: the board plays what is queued, then stops.
  Future<void> endPhoneStream() => _command(_Op.phoneEnd);

  Future<void> disconnect() async {
    final smp = _smp;
    _smp = null;
    await smp?.close();
    await device.disconnect();
    await _responses.close();
  }
}
