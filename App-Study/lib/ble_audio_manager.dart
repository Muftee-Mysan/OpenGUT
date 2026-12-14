import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/foundation.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'audio_ring_buffer.dart';
import 'bs_events.dart';
import 'detection.dart';
import 'lac_decoder.dart';
import 'phone_recorder.dart';

// Must match ble_audio.h in the firmware.
const String kAudioServiceUuid = '12345678-1234-1234-1234-123456789abc';
const String kAudioCharUuid    = '12345678-1234-1234-1234-123456789abd';
const String kAudioFormatUuid  = '12345678-1234-1234-1234-123456789abe';
const String kAudioStatusUuid  = '12345678-1234-1234-1234-123456789abf';
const String kAudioDetectUuid  = '12345678-1234-1234-1234-123456789ac0';
const String kAudioControlUuid = '12345678-1234-1234-1234-123456789ac1';
const String kAudioResponseUuid = '12345678-1234-1234-1234-123456789ac2';
const String kAudioEventsUuid = '12345678-1234-1234-1234-123456789ac3';

/// Protocol version this app speaks (Format byte 8; see ble_audio.h).
const int kProtocolVersion = 2;

/// Status flags (Status byte 0). Recording and live audio are independent.
const int kFlagRecording = 0x01;
const int kFlagStreaming = 0x02;
const int kFlagTransfer = 0x04;
const int kFlagClockSet = 0x08;
const int kFlagAnalysing = 0x10;

/// Control opcodes; each gets a Response with the same opcode.
const int kOpRecStart = 0x01;
const int kOpRecStop = 0x02;
const int kOpStreamStart = 0x03;
const int kOpStreamStop = 0x04;
const int kOpLiveAnalysis = 0x05;
const int kOpSetTime = 0x10;
const int kOpListFiles = 0x20;
const int kOpReadFile = 0x21;
const int kOpCancelRead = 0x22;
const int kOpAnalyzeFile = 0x23;

/// Response result byte: one of several entries / data chunks.
const int kResultMore = 0xFF;

/// Microphone format of the SD card recordings (firmware audio_capture.h).
const int kSdSampleRate = 16000;
const int kSdChannels = 2;

/// A WAV file on the device's SD card.
class SdRecording {
  /// Path on the card, e.g. "REC/20261212_014233.WAV".
  final String path;
  final int sizeBytes;

  const SdRecording(this.path, this.sizeBytes);

  String get fileName => path.split('/').last;

  /// Length of the audio, from the file size (16 kHz stereo 16-bit WAV).
  Duration get duration {
    final audioBytes = (sizeBytes - 44).clamp(0, sizeBytes);
    return Duration(milliseconds: audioBytes * 1000 ~/ (kSdSampleRate * kSdChannels * 2));
  }

  /// Date and time from names like 20261212_014233.WAV, else null.
  DateTime? get recordedAt {
    final m = RegExp(r'(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})').firstMatch(fileName);
    if (m == null) return null;
    int g(int i) => int.parse(m.group(i)!);
    return DateTime(g(1), g(2), g(3), g(4), g(5), g(6));
  }
}

/// The device refused or failed a command.
class DeviceException implements Exception {
  final int code; // negative errno
  DeviceException(this.code);

  @override
  String toString() => BleAudioManager.describeDeviceError(code) ?? 'Device error $code';
}

// Standard Device Information service (device_info.c in the firmware).
const String kDisServiceUuid = '0000180a-0000-1000-8000-00805f9b34fb';
const String kDisFirmwareRevUuid = '00002a26-0000-1000-8000-00805f9b34fb';
const String kDisModelNumberUuid = '00002a24-0000-1000-8000-00805f9b34fb';
const String kSmpServiceUuidWeb = '8d53dc1d-1db7-4cd3-868b-8a527460aa84';

/// Highest sample rate the firmware can send; ring buffers are sized for it.
const int kMaxSampleRateHz = 16000;

/// Seconds of audio kept per channel (matches the slowest timebase preset).
const int kBufferSeconds = 10;

/// Codec ids from the firmware's Format characteristic.
const int kCodecPcm = 0;
const int kCodecLac = 1;

/// Packet format (firmware packet_version 3):
///   bytes 0..1 : uint16 LE frame index of the first frame in the packet
///   codec 0    : bytes 2..n interleaved int16 LE samples  L0 R0 L1 R1 ...
///   codec 1    : bytes 2..n LAC lossless payload (see lac_decoder.dart)
///
/// The frame index keeps counting even when the firmware drops audio, so
/// a jump tells us exactly how many frames are missing; we fill them with
/// silence so the waveform timeline stays correct.
class BleAudioManager {
  /// One ring buffer per channel: [0] = left, [1] = right.
  final List<AudioRingBuffer> channelBuffers = List.generate(
    2,
    (_) => AudioRingBuffer(capacity: kMaxSampleRateHz * kBufferSeconds),
  );

  /// Left channel -- kept for code that expects a single buffer.
  AudioRingBuffer get ringBuffer => channelBuffers[0];

  /// Current stream format, read from the firmware's Format characteristic.
  int sampleRate = 8000;
  int channels = 2;
  int codec = kCodecPcm;

  /// From the Device Information service; null on older firmware that
  /// doesn't have it. firmwareVersion is e.g. "1.3.0+0", boardName e.g.
  /// "adafruit_feather_nrf52840".
  String? firmwareVersion;
  String? boardName;

  BluetoothDevice? _device;
  BluetoothCharacteristic? _audioChar;
  BluetoothCharacteristic? _controlChar;
  BluetoothCharacteristic? _responseChar;
  int _protocolVersion = 0;

  int _flags = 0;
  int _lastResult = 0;
  int _deviceFramesSent = 0;
  int _deviceFramesDropped = 0;
  DateTime? _recordingSince;
  DateTime? _streamingSince;

  /// Commands waiting for their Response, by opcode.
  final Map<int, Completer<List<int>>> _pending = {};
  _FileListJob? _listJob;
  _DownloadJob? _download;
  _AnalyzeJob? _analyze;

  /// Results of [analyzeRecording], by recording (kept while the app runs).
  final Map<String, BsFileResult> bsFileResults = {};
  static String bsFileKey(SdRecording rec) => '${rec.path}|${rec.sizeBytes}';
  StreamSubscription<List<int>>? _responseSubscription;

  StreamSubscription<List<int>>? _notifySubscription;
  StreamSubscription<List<int>>? _statusSubscription;
  StreamSubscription<List<int>>? _detectSubscription;
  StreamSubscription<List<int>>? _bsSubscription;
  StreamSubscription<BluetoothConnectionState>? _connectionSubscription;
  StreamSubscription<List<ScanResult>>? _scanSubscription;

  final _connectionController = StreamController<bool>.broadcast();
  final _deviceController     = StreamController<BluetoothDevice>.broadcast();
  final _recordingController  = StreamController<bool>.broadcast();
  final _phoneRecController   = StreamController<bool>.broadcast();
  final _savedController      = StreamController<String>.broadcast();
  final _detectController     = StreamController<DetectionResult>.broadcast();
  final _stateController      = StreamController<int>.broadcast();
  final _recFileController    = StreamController<String>.broadcast();
  final _bsController         = StreamController<BsEvent>.broadcast();

  // ── Bowel sounds from the board's feature-based classifier ────────────────

  /// The connected firmware has the Events characteristic (3.1.0+).
  bool hasBsEvents = false;

  /// The connected firmware has the older ML model (Detect characteristic).
  bool hasModelDetection = false;

  /// Latest events of the current / last session, oldest first.
  final List<BsEvent> bsEvents = [];
  static const int _maxBsEvents = 100;

  /// Last message from the board (session totals), or null.
  BsEvent? bsLatest;

  /// Emits every new event.
  Stream<BsEvent> get bsEventStream => _bsController.stream;

  /// Recent results from the board's bowel-sound model, oldest first.
  final List<DetectionResult> detectionHistory = [];

  /// Running totals for the current recording (events, rate, last event).
  final DetectionSession detectionSession = DetectionSession();
  static const int _maxDetectionHistory = 60;

  bool _isRecording = false;

  /// Saving the received audio to a WAV file on the phone.
  PhoneRecorder? _phoneRecorder;
  Future<void>? _phoneStarting;

  /// When true, a phone recording starts and stops automatically with the
  /// device's SD recording. Off: recordings are kept on the SD card only.
  bool autoSaveToPhone = false;

  int? _expectedFrame;
  int _packetsReceived = 0;
  int _framesLost = 0;
  int _framesReceived = 0;
  int _bytesReceived = 0;
  int _decodeErrors = 0;

  Stream<bool> get connectionStream => _connectionController.stream;
  Stream<BluetoothDevice> get deviceStream => _deviceController.stream;

  /// true when the device starts writing to the SD card (audio starts
  /// streaming), false when the recording stops.
  Stream<bool> get recordingStream => _recordingController.stream;
  bool get isRecording => _isRecording;

  /// true while the received audio is being saved to the phone.
  Stream<bool> get phoneRecordingStream => _phoneRecController.stream;
  bool get isSavingToPhone => _phoneRecorder != null;
  PhoneRecorder? get phoneRecording => _phoneRecorder;

  /// Emits the name of each finished WAV file (saved on the phone, or
  /// downloaded in the browser).
  Stream<String> get savedFileStream => _savedController.stream;

  /// Emits each bowel-sound model result from the board.
  Stream<DetectionResult> get detectionStream => _detectController.stream;

  // ── Device control (protocol 2: recording and live audio independent) ─────

  /// Emits the Status flags on every status update from the device
  /// (also once a second while something runs).
  Stream<int> get deviceStateStream => _stateController.stream;

  /// Path of each new SD recording, e.g. "REC/20261212_014233.WAV".
  Stream<String> get recordingFileStream => _recFileController.stream;

  /// Live audio is on (the device sends the microphones to the app).
  bool get isStreaming => (_flags & kFlagStreaming) != 0;
  bool get isLive => isStreaming;

  /// Live analysis is on: the board classifies the running recording
  /// (firmware 3.3.0+; events on [bsEventStream]).
  bool get isLiveAnalysing => (_flags & kFlagAnalysing) != 0;

  /// Turns live analysis on / off. Only while recording; it also ends with
  /// the recording.
  Future<void> setLiveAnalysis(bool on) => _command(kOpLiveAnalysis, [on ? 1 : 0]);

  /// The device is sending a file to the app.
  bool get isTransferring => (_flags & kFlagTransfer) != 0;

  /// True if the connected firmware supports app control (protocol 2+).
  bool get canControl =>
      _controlChar != null && _responseChar != null && _protocolVersion >= kProtocolVersion;

  /// When the current recording / live audio started, or null.
  DateTime? get recordingSince => _recordingSince;
  DateTime? get streamingSince => _streamingSince;

  /// Result of the device's last command: 0 = OK, else a negative errno.
  int get lastResult => _lastResult;

  /// Plain-words explanation of [lastResult], or null when it was OK.
  String? get lastResultMessage => describeDeviceError(_lastResult);

  /// Live-audio frames the device has sent / had to drop because the
  /// Bluetooth link fell behind, since live audio started.
  int? get deviceFramesSent => _hasDeviceCounters ? _deviceFramesSent : null;
  int? get deviceFramesDropped => _hasDeviceCounters ? _deviceFramesDropped : null;
  bool _hasDeviceCounters = false;

  static String? describeDeviceError(int code) {
    switch (code) {
      case 0:
        return null;
      case -19: // ENODEV
      case -5: // EIO
        return 'No SD card found. Insert a card and try again.';
      case -134: // ENOTSUP
        return 'This device has no SD card slot.';
      case -28: // ENOSPC
        return 'The SD card is full.';
      case -16: // EBUSY
        return 'The device is busy: stop recording and live sound first, or wait for the running analysis.';
      case -140: // ECANCELED
        return 'Cancelled.';
      case -2: // ENOENT
        return 'The file is no longer on the SD card.';
      case -61: // ENODATA
        return 'The microphones are not delivering audio.';
      default:
        return 'The device reported an error ($code).';
    }
  }

  /// Start / stop recording to the SD card. Doesn't touch live audio.
  Future<void> startRecording() => _command(kOpRecStart);
  Future<void> stopRecording() => _command(kOpRecStop);

  /// Start / stop live audio. Doesn't touch the recording.
  Future<void> startLiveAudio() => _command(kOpStreamStart);
  Future<void> stopLiveAudio() => _command(kOpStreamStop);

  /// Sets the device clock (used to name recordings) to this phone's time.
  /// Sets the device clock (used to name recordings) to this phone's time.
  Future<void> syncClock() {
    final now = DateTime.now();
    final secs = now.millisecondsSinceEpoch ~/ 1000;
    // Two 32-bit halves: browsers (dart2js) don't support setInt64.
    final args = ByteData(10)
      ..setUint32(0, secs % 0x100000000, Endian.little)
      ..setInt32(4, secs ~/ 0x100000000, Endian.little)
      ..setInt16(8, now.timeZoneOffset.inMinutes, Endian.little);
    return _command(kOpSetTime, args.buffer.asUint8List());
  }

  /// The last list of recordings read from the SD card (null: not read yet).
  List<SdRecording>? sdFiles;

  /// The WAV files on the SD card, newest first.
  Future<List<SdRecording>> listRecordings() async {
    if (_listJob != null) return _listJob!.done.future;
    final job = _FileListJob();
    _listJob = job;
    try {
      await _write([kOpListFiles]);
      final all = await job.done.future.timeout(const Duration(seconds: 20));
      // the same file can be listed twice if two reads overlap
      final seen = <String>{};
      final list = all.where((f) => seen.add(f.path)).toList();
      list.sort((a, b) => b.fileName.compareTo(a.fileName));
      sdFiles = list;
      return list;
    } finally {
      _listJob = null;
    }
  }

  /// Copies one recording from the SD card over Bluetooth.
  /// [onProgress] gets (bytes received, total bytes).
  Future<Uint8List> downloadRecording(SdRecording rec,
      {void Function(int received, int total)? onProgress}) async {
    if (_download != null) throw StateError('Another file is being copied.');
    final job = _DownloadJob(rec.sizeBytes, onProgress);
    _download = job;
    try {
      await _write([kOpReadFile, ...utf8.encode(rec.path)]);
      return await job.done.future;
    } finally {
      job.dispose();
      _download = null;
    }
  }

  /// Runs the board's bowel-sound classifier on a recording on the SD card
  /// (firmware 3.2.0+). The board reads the file itself: nothing is copied.
  /// [onProgress] gets (ms analysed, total ms); [onEvent] each event as it
  /// is found. Not possible while recording or live sound is on.
  Future<BsFileResult> analyzeRecording(SdRecording rec,
      {void Function(int doneMs, int totalMs)? onProgress, void Function(BsEvent e)? onEvent}) async {
    if (_analyze != null) throw StateError('Another recording is being analysed.');
    final job = _AnalyzeJob(rec, onProgress, onEvent);
    _analyze = job;
    try {
      await _write([kOpAnalyzeFile, ...utf8.encode(rec.path)]);
      final r = await job.done.future;
      bsFileResults[bsFileKey(rec)] = r;
      return r;
    } finally {
      job.dispose();
      _analyze = null;
    }
  }

  /// Stops a running [analyzeRecording] (it then throws "Cancelled").
  Future<void> cancelAnalysis() async {
    if (_analyze == null) return;
    try {
      await _write([kOpCancelRead]);
    } catch (_) {}
  }

  /// Stops a running [downloadRecording] (it then throws).
  Future<void> cancelDownload() async {
    if (_download == null) return;
    try {
      await _write([kOpCancelRead]);
    } catch (_) {}
  }

  Future<void> _write(List<int> data) async {
    final c = _controlChar;
    if (c == null || !canControl) {
      throw StateError('Update the device firmware to control it from the app.');
    }
    await c.write(data, withoutResponse: false);
  }

  /// Sends [op] and waits for its Response; throws [DeviceException] if the
  /// device reports an error.
  Future<List<int>> _command(int op, [List<int> args = const []]) async {
    final done = Completer<List<int>>();
    _pending[op]?.completeError(StateError('replaced'));
    _pending[op] = done;
    try {
      await _write([op, ...args]);
      return await done.future.timeout(const Duration(seconds: 8));
    } finally {
      if (identical(_pending[op], done)) _pending.remove(op);
    }
  }

  /// Response: [opcode][result][payload].
  void _onResponse(List<int> value) {
    if (value.length < 2) return;
    final op = value[0];
    final result = value[1];
    final payload = value.sublist(2);
    final error = (result == 0 || result == kResultMore) ? 0 : -result;

    switch (op) {
      case kOpListFiles:
        final job = _listJob;
        if (job == null) return;
        if (result == kResultMore) {
          if (payload.length > 4) {
            final size = ByteData.sublistView(Uint8List.fromList(payload)).getUint32(0, Endian.little);
            job.items.add(SdRecording(utf8.decode(payload.sublist(4), allowMalformed: true), size));
          }
        } else if (!job.done.isCompleted) {
          error == 0 ? job.done.complete(job.items) : job.done.completeError(DeviceException(error));
        }
        return;

      case kOpReadFile:
        final job = _download;
        if (job == null) return;
        if (result == kResultMore) {
          job.add(payload);
        } else {
          job.finish(error);
        }
        return;

      case kOpAnalyzeFile:
        final job = _analyze;
        if (job == null) return;
        if (result == kResultMore) {
          job.add(payload);
        } else {
          job.finish(payload, error);
        }
        return;

      case kOpRecStart:
        if (error == 0 && payload.isNotEmpty && !_recFileController.isClosed) {
          _recFileController.add(utf8.decode(payload, allowMalformed: true));
        }
        break;
    }

    final waiting = _pending.remove(op);
    if (waiting != null && !waiting.isCompleted) {
      error == 0 ? waiting.complete(payload) : waiting.completeError(DeviceException(error));
    }
  }

  // ── Saving to the phone ───────────────────────────────────────────────────

  /// Starts saving the received audio to a new WAV file. Safe to call
  /// repeatedly; does nothing if already saving.
  Future<void> startPhoneRecording() {
    if (_phoneRecorder != null) return Future.value();
    return _phoneStarting ??= () async {
      try {
        _phoneRecorder = await PhoneRecorder.start(
          sampleRate: sampleRate,
          channels: channels,
          source: formatLabel,
        );
        if (!_phoneRecController.isClosed) _phoneRecController.add(true);
      } finally {
        _phoneStarting = null;
      }
    }();
  }

  /// Finishes the current phone recording. Returns the saved file name, or
  /// null if nothing was being saved (or no audio arrived).
  Future<String?> stopPhoneRecording() async {
    if (_phoneStarting != null) await _phoneStarting;
    final r = _phoneRecorder;
    if (r == null) return null;
    _phoneRecorder = null;
    if (!_phoneRecController.isClosed) _phoneRecController.add(false);

    final name = await r.stop();
    if (name != null && !_savedController.isClosed) _savedController.add(name);
    return name;
  }

  bool get isConnected => _device != null;

  /// The connected device, or null. Used by the firmware updater.
  BluetoothDevice? get device => _device;

  /// Name the device advertises (e.g. "Feather-OTA"), or null.
  String? get deviceName {
    final name = _device?.platformName;
    return (name == null || name.isEmpty) ? null : name;
  }

  int get packetsReceived => _packetsReceived;

  /// Audio frames the firmware produced but that never arrived.
  int get framesLost => _framesLost;

  /// Audio frames received over Bluetooth (live audio).
  int get framesReceived => _framesReceived;

  /// Packets that failed to decode (counted as lost audio).
  int get decodeErrors => _decodeErrors;

  /// Bytes received as a fraction of the raw 16-bit size (1.0 = no
  /// compression). Includes the 2-byte frame index in each packet.
  double get compressionRatio => _framesReceived == 0
      ? 1.0
      : _bytesReceived / (_framesReceived * 2 * channels);

  /// Human-readable format, e.g. "8 kHz stereo, lossless".
  String get formatLabel {
    final khz = sampleRate % 1000 == 0
        ? '${sampleRate ~/ 1000}'
        : (sampleRate / 1000).toStringAsFixed(1);
    final ch = channels == 2 ? 'stereo' : 'mono';
    return codec == kCodecLac ? '$khz kHz $ch, lossless' : '$khz kHz $ch';
  }

  // ── Scanning ──────────────────────────────────────────────────────────────

  /// Completes when the scan has finished (timeout reached or stopped).
  Future<void> startScan({Duration timeout = const Duration(seconds: 10)}) async {
    // Browser: Chrome only opens its device chooser straight from a click,
    // so nothing may be awaited before FlutterBluePlus.startScan.
    final previous = _scanSubscription;
    _scanSubscription = FlutterBluePlus.scanResults.listen((results) {
      for (final result in results) {
        _deviceController.add(result.device);
      }
    });
    unawaited(previous?.cancel());

    await FlutterBluePlus.startScan(
      withServices: [Guid(kAudioServiceUuid)],
      // Browser only: other services the page may use (version / board,
      // firmware updates). Without these, Chrome hides them.
      webOptionalServices: [Guid(kDisServiceUuid), Guid(kSmpServiceUuidWeb)],
      timeout: timeout,
    );

    await FlutterBluePlus.isScanning.where((scanning) => !scanning).first;
  }
  

  Future<void> stopScan() async {
    await FlutterBluePlus.stopScan();
    await _scanSubscription?.cancel();
    _scanSubscription = null;
  }

  // ── Connection ────────────────────────────────────────────────────────────

  Future<void> connectToDevice(BluetoothDevice device) async {
    if (_device != null) await disconnect();

    await stopScan();
    _device = device;

    // connectionState first emits the CURRENT state, which is still
    // "disconnected" before connect() runs. Only a disconnect after the
    // link was up is a real one.
    var linkUp = false;
    _connectionSubscription = device.connectionState.listen((state) {
      if (state == BluetoothConnectionState.connected) {
        linkUp = true;
      } else if (state == BluetoothConnectionState.disconnected && linkUp) {
        _onDisconnected();
      }
    });

    try {
      await device.connect(autoConnect: false, mtu: null);
      // Android only: the browser and iOS choose these themselves.
      if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
        await Future.delayed(const Duration(milliseconds: 1500));
        try {
          await device.requestMtu(247, timeout: 5);
        } catch (e) {
          // ignore: avoid_print
          print('MTU request failed (continuing with default): $e');
        }
        try {
          await device.requestConnectionPriority(
            connectionPriorityRequest: ConnectionPriority.high,
          );
        } catch (_) {}
      }

      await _discoverAndSubscribe(device);
      _connectionController.add(true);
    } catch (e) {
      // A failed connect or lookup must look like "never connected".
      await disconnect();
      rethrow;
    }
  }

  /// Turns on notifications. Browsers on Windows can be slow on the first
  /// connection (Windows reads all services first), so wait longer and
  /// try twice.
  /// Turns on notifications. In the browser, older flutter_blue_plus
  /// versions turn them on but then wait for a confirmation Web Bluetooth
  /// never sends, and time out. Notifications already work at that point,
  /// so a timeout there is not an error.
  Future<void> _notifyOn(BluetoothCharacteristic c) async {
    if (!kIsWeb) {
      await c.setNotifyValue(true);
      return;
    }
    try {
      await c.setNotifyValue(true, timeout: 2);
    } catch (e) {
      if (!'$e'.contains('Timed out')) rethrow; // a real error
    }
  }

  Future<void> _discoverAndSubscribe(BluetoothDevice device) async {
    final services = await device.discoverServices();

    await _readDeviceInfo(services);

    for (final service in services) {
      if (!_uuidMatches(service.uuid, kAudioServiceUuid)) continue;

      BluetoothCharacteristic? dataChar;
      BluetoothCharacteristic? formatChar;
      BluetoothCharacteristic? statusChar;
      BluetoothCharacteristic? detectChar;
      BluetoothCharacteristic? eventsChar;
      _controlChar = null;
      _responseChar = null;
      for (final c in service.characteristics) {
        if (_uuidMatches(c.uuid, kAudioControlUuid)) _controlChar = c;
        if (_uuidMatches(c.uuid, kAudioResponseUuid)) _responseChar = c;
        if (_uuidMatches(c.uuid, kAudioDetectUuid)) detectChar = c;
        if (_uuidMatches(c.uuid, kAudioCharUuid)) dataChar = c;
        if (_uuidMatches(c.uuid, kAudioFormatUuid)) formatChar = c;
        if (_uuidMatches(c.uuid, kAudioStatusUuid)) statusChar = c;
        if (_uuidMatches(c.uuid, kAudioEventsUuid)) eventsChar = c;
      }

      if (dataChar == null) break;

      if (formatChar != null) {
        await _readFormat(formatChar);
      }

      _audioChar = dataChar;
      _resetStream();

      _notifySubscription = dataChar.onValueReceived.listen(
        _onPacketReceived,
        onError: (_) => _onDisconnected(),
      );
      device.cancelWhenDisconnected(_notifySubscription!);

      await _notifyOn(dataChar);

      if (_responseChar != null) {
        _responseSubscription = _responseChar!.onValueReceived.listen(_onResponse);
        device.cancelWhenDisconnected(_responseSubscription!);
        await _notifyOn(_responseChar!);
      }
      if (statusChar != null) {
        await _subscribeStatus(device, statusChar);
      }
      // The device names recordings by date and time: give it the clock.
      if (canControl) {
        try {
          await syncClock();
        } catch (_) {
          // Not worth failing the connection over: files are then numbered.
        }
      }
      hasModelDetection = detectChar != null;
      if (detectChar != null) {
        _detectSubscription = detectChar.onValueReceived.listen(_onDetection);
        device.cancelWhenDisconnected(_detectSubscription!);
        await _notifyOn(detectChar);
      }
      hasBsEvents = eventsChar != null;
      if (eventsChar != null) {
        _bsSubscription = eventsChar.onValueReceived.listen(_onBsEvent);
        device.cancelWhenDisconnected(_bsSubscription!);
        await _notifyOn(eventsChar);
        // Session totals so far (events sent before this connection).
        try {
          _onBsEvent(await eventsChar.read());
        } catch (_) {}
      }
      return;
    }

    throw Exception(
      'Audio GATT characteristic not found. '
      'Check that the firmware UUIDs match the ones in ble_audio_manager.dart.',
    );
  }

  /// Firmware version and board from the Device Information service.
  /// Older firmware doesn't have it; then both stay null. Never throws.
  Future<void> _readDeviceInfo(List<BluetoothService> services) async {
    firmwareVersion = null;
    boardName = null;
    for (final service in services) {
      if (!_uuidMatches(service.uuid, kDisServiceUuid)) continue;
      for (final c in service.characteristics) {
        try {
          if (_uuidMatches(c.uuid, kDisFirmwareRevUuid)) {
            firmwareVersion = _readString(await c.read());
          } else if (_uuidMatches(c.uuid, kDisModelNumberUuid)) {
            boardName = _readString(await c.read());
          }
        } catch (_) {
          // Not worth failing the connection over.
        }
      }
      return;
    }
  }

  static String? _readString(List<int> value) {
    final s = utf8.decode(value, allowMalformed: true).replaceAll('\u0000', '').trim();
    return s.isEmpty ? null : s;
  }

  /// Format value: u32 LE sample rate, u8 channels, u8 bits, u8 version,
  /// and from version 3 on, u8 codec (0 = raw PCM, 1 = LAC lossless).
  Future<void> _readFormat(BluetoothCharacteristic c) async {
    _protocolVersion = 0;
    sampleRate = 8000;
    channels = 2;
    codec = kCodecPcm;

    final value = await c.read();
    if (value.length < 7) return;

    final view = ByteData.sublistView(Uint8List.fromList(value));
    final rate = view.getUint32(0, Endian.little);
    final ch = value[4];
    final bits = value[5];
    final version = value[6];

    if (rate > 0 && rate <= kMaxSampleRateHz && (ch == 1 || ch == 2) && bits == 16) {
      sampleRate = rate;
      channels = ch;
    }
    if (version >= 3 && value.length >= 8) {
      final id = value[7];
      if (id == kCodecPcm || id == kCodecLac) codec = id;
    }
    _protocolVersion = value.length >= 9 ? value[8] : 1;
  }

  /// Status: byte 0 = flags (kFlag*), byte 1 = result of the last command
  /// (errno number), bytes 2..5 / 6..9 = u32 LE live frames sent / dropped
  /// on the device, bytes 10..13 = u32 LE seconds since the recording
  /// started. Older firmware (protocol 1) sends a state value instead of
  /// flags: 1 = recording (with live audio), 2 = live audio.
  Future<void> _subscribeStatus(
      BluetoothDevice device, BluetoothCharacteristic c) async {
    _statusSubscription = c.onValueReceived.listen(_onStatus);
    device.cancelWhenDisconnected(_statusSubscription!);
    await _notifyOn(c);

    // Current state, in case a recording was already running on connect.
    _onStatus(await c.read());
  }

  void _onStatus(List<int> value) {
    if (value.isEmpty) return;
    var flags = value[0];
    if (_protocolVersion < 2) {
      flags = flags == 1
          ? (kFlagRecording | kFlagStreaming)
          : (flags == 2 ? kFlagStreaming : 0);
    }
    final result = value.length > 1 ? -value[1] : 0;
    final view = ByteData.sublistView(Uint8List.fromList(value));
    _hasDeviceCounters = value.length >= 10;
    if (_hasDeviceCounters) {
      _deviceFramesSent = view.getUint32(2, Endian.little);
      _deviceFramesDropped = view.getUint32(6, Endian.little);
    }
    final recSeconds = value.length >= 14 ? view.getUint32(10, Endian.little) : null;
    _setFlags(flags, result, recSeconds);
  }

  void _setFlags(int flags, int result, int? recSeconds) {
    final wasStreaming = isStreaming;
    if ((flags & kFlagAnalysing) != 0 && !isLiveAnalysing) {
      // live analysis just started: a new set of results
      bsEvents.clear();
      bsLatest = null;
    }
    _flags = flags;
    _lastResult = result;
    final now = DateTime.now();

    if (isStreaming && !wasStreaming) {
      _resetStream(); // live audio just started: fresh trace and frame counter
      _streamingSince = now;
    } else if (!isStreaming) {
      _streamingSince = null;
    }

    final recording = (flags & kFlagRecording) != 0;
    if (!recording) {
      _recordingSince = null;
    } else if (recSeconds != null) {
      // From the device, so it stays right after reconnecting.
      final since = now.subtract(Duration(seconds: recSeconds));
      if (_recordingSince == null || _recordingSince!.difference(since).abs().inSeconds > 2) {
        _recordingSince = since;
      }
    } else {
      _recordingSince ??= now;
    }

    _setRecording(recording);
    if (!_stateController.isClosed) _stateController.add(flags);
  }

  void _setRecording(bool recording) {
    if (recording == _isRecording) return;
    _isRecording = recording;

    // A new recording starts with fresh detection results. (The live trace
    // and frame counter belong to live audio, see _setFlags.)
    if (recording) {
      detectionHistory.clear();
      detectionSession.reset();
    }

    // Follow the device: save each SD recording to the phone as well.
    if (autoSaveToPhone) {
      if (recording) {
        startPhoneRecording();
      } else {
        stopPhoneRecording();
      }
    }

    if (!_recordingController.isClosed) {
      _recordingController.add(recording);
    }
  }

  void _resetStream() {
    _expectedFrame = null;
    _packetsReceived = 0;
    _framesLost = 0;
    _framesReceived = 0;
    _bytesReceived = 0;
    _decodeErrors = 0;
    for (final b in channelBuffers) {
      b.clear();
    }
  }

  // ── Detection results ─────────────────────────────────────────────────────

  void _onDetection(List<int> data) {
    final r = DetectionResult.parse(data);
    if (r == null) return;
    detectionHistory.add(r);
    if (detectionHistory.length > _maxDetectionHistory) {
      detectionHistory.removeAt(0);
    }
    detectionSession.update(detectionHistory);
    _phoneRecorder?.addDetection(r.toJson());
    if (!_detectController.isClosed) _detectController.add(r);
  }

  void _onBsEvent(List<int> data) {
    final e = BsEvent.parse(data);
    if (e == null) return;
    final last = bsLatest;
    if (last != null && e.session != last.session) {
      bsEvents.clear(); // the mics restarted: a new session
    } else if (last != null && e.seq <= last.seq) {
      return; // already have it (read after connecting)
    }
    bsLatest = e;
    bsEvents.add(e);
    if (bsEvents.length > _maxBsEvents) bsEvents.removeAt(0);
    if (!_bsController.isClosed) _bsController.add(e);
  }

  // ── Packet handling ───────────────────────────────────────────────────────

  void _onPacketReceived(List<int> data) {
    if (data.length < 3) return;

    final bytes = data is Uint8List ? data : Uint8List.fromList(data);
    final view = ByteData.sublistView(bytes);
    final frameIndex = view.getUint16(0, Endian.little);

    // Turn the payload into one sample list per channel.
    final List<Int16List> chans;
    if (codec == kCodecLac) {
      final decoded = LacDecoder.decode(bytes, 2, channels);
      if (decoded == null) {
        // Corrupt packet: skip it. The next packet's frame index shows the
        // gap, which is then filled with silence like any lost packet.
        _decodeErrors++;
        return;
      }
      chans = decoded;
    } else {
      final frameBytes = 2 * channels;
      final count = (bytes.length - 2) ~/ frameBytes;
      if (count == 0) return;
      chans = List<Int16List>.generate(channels, (ch) {
        final pcm = Int16List(count);
        for (int i = 0; i < count; i++) {
          pcm[i] = view.getInt16(2 + (i * channels + ch) * 2, Endian.little);
        }
        return pcm;
      });
    }
    final frames = chans[0].length;

    // Gap detection: fill missing frames with silence (capped at 1 s, so
    // a long outage doesn't flood the buffer with zeros).
    final expected = _expectedFrame;
    if (expected != null && frameIndex != expected) {
      final gap = (frameIndex - expected) & 0xFFFF;
      if (gap < 0x8000) {
        _framesLost += gap;
        _phoneRecorder?.addSilence(gap); // full length: keeps the file's timeline
        final fill = Int16List(gap.clamp(0, sampleRate));
        for (int ch = 0; ch < channels; ch++) {
          channelBuffers[ch].write(fill);
        }
      }
    }
    _expectedFrame = (frameIndex + frames) & 0xFFFF;
    _packetsReceived++;
    _framesReceived += frames;
    _bytesReceived += bytes.length;

    for (int ch = 0; ch < channels; ch++) {
      channelBuffers[ch].write(chans[ch]);
    }
    _phoneRecorder?.addFrames(chans);
  }

  // ── Teardown ──────────────────────────────────────────────────────────────

  Future<void> disconnect() async {
    await _notifySubscription?.cancel();
    _notifySubscription = null;
    await _statusSubscription?.cancel();
    _statusSubscription = null;
    await _detectSubscription?.cancel();
    _detectSubscription = null;
    await _bsSubscription?.cancel();
    _bsSubscription = null;
    await _responseSubscription?.cancel();
    _responseSubscription = null;
    await _connectionSubscription?.cancel();
    _connectionSubscription = null;
    await _device?.disconnect();
    _onDisconnected();
  }

  void _onDisconnected() {
    if (_device == null && _audioChar == null) return; // already handled
    _device = null;
    _audioChar = null;
    _controlChar = null;
    _responseChar = null;
    _protocolVersion = 0;
    _flags = 0;
    _lastResult = 0;
    _recordingSince = null;
    _streamingSince = null;
    _hasDeviceCounters = false;
    for (final c in _pending.values) {
      if (!c.isCompleted) c.completeError(StateError('Disconnected'));
    }
    _pending.clear();
    if (_listJob != null && !_listJob!.done.isCompleted) {
      _listJob!.done.completeError(StateError('Disconnected'));
    }
    _download?.fail(StateError('Disconnected'));
    _analyze?.fail(StateError('The connection to the device was lost.'));
    if (!_stateController.isClosed) _stateController.add(0);
    _expectedFrame = null;
    firmwareVersion = null;
    boardName = null;
    hasBsEvents = false;
    hasModelDetection = false;
    sdFiles = null;
    for (final b in channelBuffers) {
      b.clear();
    }
    _setRecording(false);
    stopPhoneRecording(); // finish the file if the link dropped mid-recording
    if (!_connectionController.isClosed) {
      _connectionController.add(false);
    }
  }

  Future<void> dispose() async {
    await disconnect();
    await stopScan();
    await stopPhoneRecording();
    await _connectionController.close();
    await _deviceController.close();
    await _recordingController.close();
    await _phoneRecController.close();
    await _savedController.close();
    await _detectController.close();
    await _stateController.close();
    await _recFileController.close();
    await _bsController.close();
  }

  /// Compares UUIDs whatever form the platform reports them in: short
  /// ("180a"), 32-bit or full 128-bit.
  bool _uuidMatches(Guid guid, String target) =>
      _fullUuid(guid.toString()) == _fullUuid(target);

  static String _fullUuid(String uuid) {
    final u = uuid.toLowerCase();
    if (u.length == 4) return '0000$u-0000-1000-8000-00805f9b34fb';
    if (u.length == 8) return '$u-0000-1000-8000-00805f9b34fb';
    return u;
  }
}

/// Collects LIST_FILES entries until the final response.
class _FileListJob {
  final items = <SdRecording>[];
  final done = Completer<List<SdRecording>>();
}

/// Collects READ_FILE data until the final response.
class _DownloadJob {
  _DownloadJob(this.expected, this.onProgress) {
    _arm();
  }

  final int expected;
  final void Function(int received, int total)? onProgress;
  final _bytes = BytesBuilder(copy: false);
  final done = Completer<Uint8List>();
  Timer? _idle;

  /// No data for this long means the transfer died.
  static const _idleTimeout = Duration(seconds: 10);

  void _arm() {
    _idle?.cancel();
    _idle = Timer(_idleTimeout, () => fail(TimeoutException('The device stopped sending')));
  }

  /// One chunk: u32 LE offset, then the bytes.
  void add(List<int> payload) {
    if (done.isCompleted || payload.length < 4) return;
    final offset = ByteData.sublistView(Uint8List.fromList(payload)).getUint32(0, Endian.little);
    if (offset != _bytes.length) {
      fail(StateError('Missing data at byte ${_bytes.length}'));
      return;
    }
    _bytes.add(payload.sublist(4));
    _arm();
    onProgress?.call(_bytes.length, expected);
  }

  void finish(int error) {
    if (done.isCompleted) return;
    _idle?.cancel();
    if (error != 0) {
      done.completeError(DeviceException(error));
    } else {
      done.complete(_bytes.takeBytes());
    }
  }

  void fail(Object e) {
    if (done.isCompleted) return;
    _idle?.cancel();
    done.completeError(e);
  }

  void dispose() => _idle?.cancel();
}

/// Follows a running ANALYZE_FILE until its final response.
class _AnalyzeJob {
  _AnalyzeJob(this.rec, this.onProgress, this.onEvent) {
    _arm();
  }

  final SdRecording rec;
  final void Function(int doneMs, int totalMs)? onProgress;
  final void Function(BsEvent e)? onEvent;
  final done = Completer<BsFileResult>();
  final events = <BsEvent>[];
  int _totalMs = 0;
  Timer? _idle;

  /// Progress arrives twice a second; this long without anything means it died.
  static const _idleTimeout = Duration(seconds: 15);

  void _arm() {
    _idle?.cancel();
    _idle = Timer(_idleTimeout, () => fail(TimeoutException('The device stopped answering')));
  }

  void add(List<int> p) {
    if (done.isCompleted || p.isEmpty) return;
    _arm();
    if (p[0] == 0 && p.length >= 9) {
      final v = ByteData.sublistView(Uint8List.fromList(p));
      _totalMs = v.getUint32(5, Endian.little);
      onProgress?.call(v.getUint32(1, Endian.little), _totalMs);
    } else if (p[0] == 1) {
      final e = BsEvent.parse(p.sublist(1));
      if (e != null) {
        events.add(e);
        onEvent?.call(e);
      }
    }
  }

  void finish(List<int> p, int error) {
    if (done.isCompleted) return;
    _idle?.cancel();
    if (error != 0) {
      done.completeError(DeviceException(error));
      return;
    }
    final v = ByteData.sublistView(Uint8List.fromList(p));
    final analysedMs = p.length >= 4 ? v.getUint32(0, Endian.little) : 0;
    final kept = [
      for (var t = 0; t < 6; t++) p.length >= 10 + 2 * t ? v.getUint16(8 + 2 * t, Endian.little) : 0
    ];
    done.complete(BsFileResult(
      path: rec.path,
      events: List.unmodifiable(events),
      analysedMs: analysedMs,
      totalMs: _totalMs > 0 ? _totalMs : analysedMs,
      keptByType: kept,
    ));
  }

  void fail(Object e) {
    if (done.isCompleted) return;
    _idle?.cancel();
    done.completeError(e);
  }

  void dispose() => _idle?.cancel();
}
