import 'dart:async';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:firebase_storage/firebase_storage.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:mcumgr_flutter/models/firmware_upgrade_mode.dart';

import '../ble_audio_manager.dart';
import 'firmware_release.dart';
import 'smp_client.dart';

enum OtaPhase {
  idle,
  downloading,
  checking,
  uploading,
  restarting,
  reconnecting,
  done,
  failed,
}

/// Runs one firmware update from start to finish:
///
///   1. download the signed image from Firebase Storage
///   2. check its size, SHA-256, MCUboot header and version
///   3. hand the Bluetooth link to mcumgr and upload it ("test" mode:
///      the device installs it on reset but only keeps it once the new
///      firmware confirms itself, see ota.c)
///   4. wait for the device to restart, reconnect, and read the version
///      it now reports -- if it still reports the old one, the new
///      firmware didn't confirm itself and MCUboot rolled back
///
/// Listen to it (ChangeNotifier) for [phase], [progress] and [message].
class FirmwareUpdater extends ChangeNotifier {
  final BleAudioManager manager;

  FirmwareUpdater(this.manager);

  /// Phones (mcumgr plugin) and the browser (smp_client.dart over Web
  /// Bluetooth). The Windows app doesn't connect to the device.
  static bool get supported =>
      kIsWeb ||
      defaultTargetPlatform == TargetPlatform.android ||
      defaultTargetPlatform == TargetPlatform.iOS;

  /// How long to keep trying to reconnect after the device restarts.
  /// MCUboot swaps the two images first, which takes a while on nRF52.
  static const Duration reconnectTimeout = Duration(seconds: 120);

  OtaPhase _phase = OtaPhase.idle;
  double? _progress;
  String _message = '';
  FwVersion? _installedVersion;

  OtaPhase get phase => _phase;

  /// 0..1 during download and upload, otherwise null (indeterminate).
  double? get progress => _progress;
  String get message => _message;

  /// Version the device reported after the update (when [phase] is done
  /// or failed after reconnecting).
  FwVersion? get installedVersion => _installedVersion;

  bool get running =>
      _phase != OtaPhase.idle && _phase != OtaPhase.done && _phase != OtaPhase.failed;

  bool _cancelled = false;
  mcumgr.FirmwareUpdateManager? _mcu;
  SmpClient? _smp;

  void _set(OtaPhase phase, String message, {double? progress}) {
    _phase = phase;
    _message = message;
    _progress = progress;
    notifyListeners();
  }

  /// Reason the update can't start right now, or null if it can.
  String? blockedReason(FirmwareRelease release) {
    if (!supported) return 'Firmware updates need the phone app or the browser version.';
    if (!manager.isConnected) return 'Connect to the device first.';
    if (manager.isRecording) return 'Stop the recording on the device first.';
    if (manager.isTransferring) return 'Wait until the file copy has finished.';
    if (!release.fitsBoard(manager.boardName)) {
      return 'This firmware is for "${release.board}", but the device is '
          '"${manager.boardName}".';
    }
    return null;
  }

  Future<void> run(FirmwareRelease release) async {
    if (running) return;
    final blocked = blockedReason(release);
    if (blocked != null) {
      _set(OtaPhase.failed, blocked);
      return;
    }
    _cancelled = false;
    _installedVersion = null;
    final device = manager.device!;
    final deviceId = device.remoteId.str;

    try {
      final image = await _download(release);
      _check(release, image);

      if (kIsWeb) {
        // Browser: send it over the existing connection (smp_client.dart).
        await _uploadWeb(device, image);
      } else {
        // Phone: hand the link over to mcumgr. Audio stops anyway during
        // the upload.
        await manager.disconnect();
        await Future.delayed(const Duration(milliseconds: 800));
        _throwIfCancelled();

        await _upload(deviceId, image, release.sizeBytes);
        await _releaseMcu();
      }

      _set(OtaPhase.restarting,
          'Installing. The device restarts and swaps to the new firmware…');
      await Future.delayed(const Duration(seconds: 10));

      await _reconnectAny(device);
      _installedVersion = FwVersion.tryParse(manager.firmwareVersion);

      // The new firmware is on a trial boot until it confirms itself
      // (a few seconds after audio starts). If it can't, it resets and the
      // device comes back on the old version.
      if (_installedVersion == release.version &&
          await _waitConfirmedAny(deviceId) == false) {
        _set(OtaPhase.restarting, 'The device restarted again. Checking which firmware it runs…');
        await Future.delayed(const Duration(seconds: 10));
        await _reconnectAny(device);
        _installedVersion = FwVersion.tryParse(manager.firmwareVersion);
      }

      if (_installedVersion == release.version) {
        _set(OtaPhase.done, 'Updated to ${release.version}.');
      } else {
        _set(
          OtaPhase.failed,
          'The device is running ${_installedVersion ?? 'an unknown version'}, '
          'not ${release.version}. The new firmware did not start correctly, '
          'so the device went back to the previous one.',
        );
      }
    } on _Cancelled {
      _set(OtaPhase.failed, 'Update cancelled. The device keeps its current firmware.');
    } catch (e) {
      _set(OtaPhase.failed, 'Update failed: $e');
    } finally {
      await _releaseMcu();
      await _releaseSmp();
    }
  }

  /// Stops an upload in progress. Safe: the old firmware stays installed
  /// until the new image is complete and the device restarts.
  Future<void> cancel() async {
    _cancelled = true;
    await _mcu?.cancel();
  }

  /// Back to idle after done/failed, so the screen can offer it again.
  void reset() {
    if (running) return;
    _set(OtaPhase.idle, '');
  }

  // ── Browser (Web Bluetooth) ──────────────────────────────────────────────

  /// Upload, mark for test, reset; all over the current connection.
  Future<void> _uploadWeb(BluetoothDevice device, Uint8List image) async {
    _set(OtaPhase.uploading, 'Sending firmware to the device…', progress: 0);
    final smp = await SmpClient.open(device);
    _smp = smp;
    try {
      await smp.uploadImage(
        image,
        isCancelled: () => _cancelled,
        onProgress: (sent, total) => _set(
          OtaPhase.uploading,
          'Sending firmware to the device… '
          '${(sent / 1024).toStringAsFixed(0)} / ${(total / 1024).toStringAsFixed(0)} KB',
          progress: (sent / total).clamp(0.0, 1.0),
        ),
      );
    } on SmpException catch (e) {
      if (_cancelled) throw _Cancelled();
      throw Exception(e.message);
    }
    _throwIfCancelled();

    // The new image is in slot 1; ask for one trial boot of it.
    final slots = await smp.readImages();
    final fresh = slots.where((s) => s.slot == 1 && s.hash.isNotEmpty).toList();
    if (fresh.isEmpty) throw Exception('the device did not keep the uploaded image');
    await smp.testImage(fresh.first.hash);

    _set(OtaPhase.uploading, 'Upload complete, restarting the device…', progress: 1);
    await smp.reset();
    await _releaseSmp();
  }

  /// The browser keeps permission for the device it was given, so it can
  /// reconnect straight away (scanning would open the device chooser).
  Future<void> _reconnectWeb(BluetoothDevice device) async {
    _set(OtaPhase.reconnecting, 'Reconnecting to the device…');
    final deadline = DateTime.now().add(reconnectTimeout);
    Object? lastError;

    while (DateTime.now().isBefore(deadline)) {
      _throwIfCancelled();
      try {
        await manager.connectToDevice(device);
        if (manager.isConnected) return;
      } catch (e) {
        lastError = e;
      }
      await Future.delayed(const Duration(seconds: 3));
    }
    throw Exception('the device did not come back after restarting '
        '(${lastError ?? 'no answer'}). Turn it off and on, then connect '
        'again and check the version.');
  }

  /// Like [_waitForConfirmed], over smp_client.dart.
  Future<bool?> _waitForConfirmedWeb() async {
    _set(OtaPhase.reconnecting, 'Checking that the new firmware starts correctly…');
    final deadline = DateTime.now().add(const Duration(seconds: 45));
    final device = manager.device;
    if (device == null) return false;
    try {
      final smp = await SmpClient.open(device);
      _smp = smp;
      while (DateTime.now().isBefore(deadline)) {
        _throwIfCancelled();
        if (!manager.isConnected) return false;
        try {
          final slots = await smp.readImages();
          if (slots.any((s) => s.active && s.confirmed)) return true;
        } catch (_) {
          if (!manager.isConnected) return false;
        }
        await Future.delayed(const Duration(seconds: 3));
      }
      return manager.isConnected ? null : false;
    } on _Cancelled {
      rethrow;
    } catch (_) {
      return manager.isConnected ? null : false;
    } finally {
      await _releaseSmp();
    }
  }

  Future<void> _reconnectAny(BluetoothDevice device) =>
      kIsWeb ? _reconnectWeb(device) : _reconnect(device.remoteId.str);

  Future<bool?> _waitConfirmedAny(String deviceId) =>
      kIsWeb ? _waitForConfirmedWeb() : _waitForConfirmed(deviceId);

  Future<void> _releaseSmp() async {
    final smp = _smp;
    _smp = null;
    await smp?.close();
  }

  // ── Steps ────────────────────────────────────────────────────────────────

  Future<Uint8List> _download(FirmwareRelease release) async {
    _set(OtaPhase.downloading, 'Downloading firmware ${release.version}…', progress: 0);

    // getData() has no progress callback; the file is small (a few hundred
    // KB), so one request is fine and the bar just jumps to 100 %.
    final ref = FirebaseStorage.instance.ref(release.storagePath);
    final data = await ref.getData(release.sizeBytes + 1024);
    _throwIfCancelled();
    if (data == null) throw Exception('the firmware file is missing from storage');
    _set(OtaPhase.downloading, _message, progress: 1);
    return data;
  }

  void _check(FirmwareRelease release, Uint8List image) {
    _set(OtaPhase.checking, 'Checking the file…');

    if (image.length != release.sizeBytes) {
      throw Exception('downloaded ${image.length} bytes, expected ${release.sizeBytes}');
    }
    final digest = sha256.convert(image).toString();
    if (digest != release.sha256) {
      throw Exception('the file is damaged (SHA-256 does not match)');
    }
    final headerVersion = FwVersion.fromImageHeader(image);
    if (headerVersion == null) {
      throw Exception('the file is not a signed MCUboot image');
    }
    if (headerVersion != release.version) {
      throw Exception('the file is version $headerVersion, but the release '
          'says ${release.version}');
    }
  }

  Future<void> _upload(String deviceId, Uint8List image, int size) async {
    _set(OtaPhase.uploading, 'Sending firmware to the device…', progress: 0);

    final mcu = await mcumgr.FirmwareUpdateManagerFactory().getUpdateManager(deviceId);
    _mcu = mcu;
    final done = Completer<void>();
    var succeeded = false;
    final subs = <StreamSubscription<dynamic>>[];

    subs.add(mcu.setup().listen(
      (state) {
        if (state == mcumgr.FirmwareUpgradeState.success) {
          succeeded = true;
          if (!done.isCompleted) done.complete();
        } else if (state == mcumgr.FirmwareUpgradeState.reset ||
            state == mcumgr.FirmwareUpgradeState.test) {
          _set(OtaPhase.uploading, 'Upload complete, restarting the device…', progress: 1);
        }
      },
      onError: (Object e) {
        if (!done.isCompleted) done.completeError(e);
      },
    ));

    subs.add(mcu.progressStream.listen((p) {
      final total = p.imageSize > 0 ? p.imageSize : size;
      _set(
        OtaPhase.uploading,
        'Sending firmware to the device… '
        '${(p.bytesSent / 1024).toStringAsFixed(0)} / ${(total / 1024).toStringAsFixed(0)} KB',
        progress: (p.bytesSent / total).clamp(0.0, 1.0),
      );
    }));

    // When the library reports it stopped without "success", treat it as a
    // failure (after a short grace period in case success is still coming).
    final inProgress = mcu.updateInProgressStream;
    if (inProgress != null) {
      var started = false;
      subs.add(inProgress.listen((busy) async {
        if (busy) {
          started = true;
          return;
        }
        if (!started) return; // initial "not busy" before the upload begins
        await Future.delayed(const Duration(seconds: 2));
        if (!succeeded && !done.isCompleted) {
          done.completeError(_cancelled ? _Cancelled() : Exception('the upload stopped'));
        }
      }));
    }

    try {
      await mcu.updateWithImageData(
        imageData: image,
        configuration: const mcumgr.FirmwareUpgradeConfiguration(
          // Upload, mark as "test", reset. The new firmware confirms itself
          // once it works (ota_mark_healthy in the firmware); otherwise
          // MCUboot rolls back on the next reset.
          firmwareUpgradeMode: FirmwareUpgradeMode.testOnly,
          // Keep the device's stored settings (BLE bonds etc.).
          eraseAppSettings: false,
        ),
      );
      await done.future;
    } finally {
      for (final s in subs) {
        await s.cancel();
      }
    }
    _throwIfCancelled();
  }

  Future<void> _reconnect(String deviceId) async {
    _set(OtaPhase.reconnecting, 'Reconnecting to the device…');
    final deadline = DateTime.now().add(reconnectTimeout);
    Object? lastError;

    while (DateTime.now().isBefore(deadline)) {
      _throwIfCancelled();
      try {
        // Scan first: connecting straight to a random BLE address without a
        // fresh advertisement fails with status 133 on many Android phones.
        final device = await _findAdvertising(deviceId, const Duration(seconds: 8));
        if (device == null) continue; // not advertising yet (still installing)
        await manager.connectToDevice(device);
        return;
      } catch (e) {
        lastError = e;
        await Future.delayed(const Duration(seconds: 3));
      }
    }
    throw Exception('the device did not come back after restarting '
        '(${lastError ?? 'not found while scanning'}). Turn it off and on, '
        'then connect again and check the version.');
  }

  /// Scans until the device with [deviceId] is seen advertising, or [timeout].
  Future<BluetoothDevice?> _findAdvertising(String deviceId, Duration timeout) async {
    final found = Completer<BluetoothDevice?>();
    final sub = manager.deviceStream.listen((d) {
      if (d.remoteId.str == deviceId && !found.isCompleted) found.complete(d);
    });
    unawaited(manager.startScan(timeout: timeout).then((_) {
      if (!found.isCompleted) found.complete(null);
    }));
    try {
      return await found.future;
    } finally {
      await sub.cancel();
      await manager.stopScan();
    }
  }

  /// Polls the device's image list until the running image is confirmed.
  /// true = confirmed; false = the device dropped the connection (it reset
  /// to roll back); null = couldn't tell (then the version check decides).
  Future<bool?> _waitForConfirmed(String deviceId) async {
    _set(OtaPhase.reconnecting, 'Checking that the new firmware starts correctly…');
    // The firmware confirms itself ~3 s after audio starts, or resets after
    // 30 s if it can't (OTA_HEALTH_TIMEOUT_S in ota.c).
    final deadline = DateTime.now().add(const Duration(seconds: 45));
    mcumgr.FirmwareUpdateManager? mcu;
    StreamSubscription<dynamic>? setupSub;
    try {
      mcu = await mcumgr.FirmwareUpdateManagerFactory().getUpdateManager(deviceId);
      setupSub = mcu.setup().listen((_) {}, onError: (_) {});
      while (DateTime.now().isBefore(deadline)) {
        _throwIfCancelled();
        if (!manager.isConnected) return false;
        try {
          final slots = await mcu.readImageList();
          if (slots == null) return null;
          for (final slot in slots) {
            if (slot.active && slot.confirmed) return true;
          }
        } catch (_) {
          if (!manager.isConnected) return false;
        }
        await Future.delayed(const Duration(seconds: 3));
      }
      return manager.isConnected ? null : false;
    } on _Cancelled {
      rethrow;
    } catch (_) {
      return null;
    } finally {
      await setupSub?.cancel();
      try {
        await mcu?.kill();
      } catch (_) {}
    }
  }

  Future<void> _releaseMcu() async {
    final mcu = _mcu;
    _mcu = null;
    if (mcu == null) return;
    try {
      await mcu.kill();
    } catch (_) {}
  }

  void _throwIfCancelled() {
    if (_cancelled) throw _Cancelled();
  }

  @override
  void dispose() {
    _releaseMcu();
    super.dispose();
  }
}

class _Cancelled implements Exception {}
