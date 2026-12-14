import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'opengut_ble.dart';
import 'smp.dart';

/// Firmware updates over Bluetooth (MCUboot + mcumgr, firmware 2.0.0+).
/// Based on Lithira Budvin's firmware_updater.dart; the image comes from
/// the GitHub release (or a file on the phone) instead of Firebase.

/// Firmware version as MCUboot stores it: major.minor.revision+build.
class FwVersion implements Comparable<FwVersion> {
  final int major, minor, revision, build;

  const FwVersion(this.major, this.minor, this.revision, [this.build = 0]);

  /// Parses "2.0.0", "2.0.0+3" (Device Information), "2.0.0.3" (mcumgr) or "v2.0.0".
  static FwVersion? tryParse(String? text) {
    if (text == null) return null;
    final m = RegExp(r'^\s*v?(\d+)\.(\d+)\.(\d+)(?:[+.](\d+))?').firstMatch(text);
    if (m == null) return null;
    int part(int i) => int.tryParse(m.group(i) ?? '') ?? 0;
    return FwVersion(part(1), part(2), part(3), part(4));
  }

  @override
  int compareTo(FwVersion o) {
    for (final d in [major - o.major, minor - o.minor, revision - o.revision, build - o.build]) {
      if (d != 0) return d.sign;
    }
    return 0;
  }

  bool operator >(FwVersion o) => compareTo(o) > 0;

  @override
  bool operator ==(Object other) => other is FwVersion && compareTo(other) == 0;

  @override
  int get hashCode => Object.hash(major, minor, revision, build);

  @override
  String toString() => build == 0 ? '$major.$minor.$revision' : '$major.$minor.$revision+$build';
}

/// A signed MCUboot image (the `…-update.bin` / zephyr.signed.bin file).
class McubootImage {
  static const int magic = 0x96f3b83d;

  final Uint8List bytes;
  final FwVersion version;

  McubootImage._(this.bytes, this.version);

  /// Checks the header; throws a FormatException with a readable reason.
  factory McubootImage.parse(Uint8List bytes) {
    if (bytes.length < 32) throw const FormatException('The file is too small to be firmware.');
    final v = ByteData.sublistView(bytes);
    if (v.getUint32(0, Endian.little) != magic) {
      throw const FormatException('This is not a signed OpenGUT firmware file. '
          'Use the "…-update.bin" file from a release, not the .hex.');
    }
    final headerSize = v.getUint16(8, Endian.little);
    final imageSize = v.getUint32(12, Endian.little);
    if (headerSize + imageSize > bytes.length) {
      throw const FormatException('The firmware file is incomplete.');
    }
    return McubootImage._(
      bytes,
      FwVersion(v.getUint8(20), v.getUint8(21), v.getUint16(22, Endian.little),
          v.getUint32(24, Endian.little)),
    );
  }

  String get sizeLabel => '${(bytes.length / 1024).toStringAsFixed(0)} KB';
}

/// The latest firmware on the project's GitHub releases page.
class FirmwareRelease {
  static const String repo = 'Muftee-Mysan/OpenGUT';
  static final RegExp assetPattern = RegExp(r'board-(v\d+)-update\.bin$');

  final String tag;
  final String notes;
  final String assetName;
  final Uri downloadUrl;
  final int size;
  final String? sha256Hex; // from GitHub's asset digest, when present

  /// Board the image was built for, as the firmware reports it ("opengut-v3").
  final String board;

  const FirmwareRelease({
    required this.tag,
    required this.notes,
    required this.assetName,
    required this.downloadUrl,
    required this.size,
    required this.board,
    this.sha256Hex,
  });

  FwVersion? get version => FwVersion.tryParse(tag);

  /// Reads the latest release. Null when it has no update file (releases
  /// before 2.0.0 only have the .hex for the DK).
  static Future<FirmwareRelease?> fetchLatest({String? board}) async {
    final json = jsonDecode(utf8.decode(
        await _get(Uri.https('api.github.com', '/repos/$repo/releases/latest'),
            accept: 'application/vnd.github+json'))) as Map<String, dynamic>;
    for (final a in (json['assets'] as List? ?? const [])) {
      if (a is! Map) continue;
      final name = a['name'] as String? ?? '';
      final m = assetPattern.firstMatch(name);
      if (m == null) continue;
      final assetBoard = 'opengut-${m.group(1)}';
      if (board != null && board.isNotEmpty && board != assetBoard) continue;
      final digest = a['digest'] as String?;
      return FirmwareRelease(
        tag: json['tag_name'] as String? ?? '',
        notes: json['body'] as String? ?? '',
        assetName: name,
        downloadUrl: Uri.parse(a['browser_download_url'] as String),
        size: (a['size'] as num?)?.toInt() ?? 0,
        board: assetBoard,
        sha256Hex: digest != null && digest.startsWith('sha256:') ? digest.substring(7) : null,
      );
    }
    return null;
  }

  /// Downloads and checks the image (size, SHA-256, MCUboot header, version).
  Future<McubootImage> download() async {
    final bytes = await _get(downloadUrl);
    if (size > 0 && bytes.length != size) {
      throw FormatException('Downloaded ${bytes.length} bytes, expected $size.');
    }
    if (sha256Hex != null && sha256.convert(bytes).toString() != sha256Hex) {
      throw const FormatException('The download is damaged (SHA-256 does not match).');
    }
    final image = McubootImage.parse(bytes);
    final release = version;
    if (release != null &&
        (image.version.major != release.major ||
            image.version.minor != release.minor ||
            image.version.revision != release.revision)) {
      throw FormatException('The file is version ${image.version}, but the release is $tag.');
    }
    return image;
  }

  static Future<Uint8List> _get(Uri url, {String? accept}) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    try {
      final request = await client.getUrl(url);
      request.headers.set(HttpHeaders.userAgentHeader, 'OpenGUT-Live');
      if (accept != null) request.headers.set(HttpHeaders.acceptHeader, accept);
      final response = await request.close().timeout(const Duration(seconds: 30));
      if (response.statusCode == 404) {
        throw const HttpException('No firmware release found.');
      }
      if (response.statusCode != 200) {
        throw HttpException('GitHub answered ${response.statusCode}.');
      }
      final builder = BytesBuilder(copy: false);
      await for (final chunk in response.timeout(const Duration(seconds: 30))) {
        builder.add(chunk);
      }
      return builder.takeBytes();
    } finally {
      client.close();
    }
  }
}

enum OtaPhase { idle, uploading, restarting, verifying, done, failed }

/// One update, start to finish. Kept by the home page so it survives the
/// reconnect after the board restarts:
///
///   1. [start]: stop the live views, upload to slot 1, mark it for a test
///      boot, reset the board
///   2. the home page reconnects when the board advertises again
///   3. [verify]: the new firmware confirms itself once Bluetooth is up;
///      if the board runs the old version instead, MCUboot rolled back
class FirmwareUpdater extends ChangeNotifier {
  OtaPhase _phase = OtaPhase.idle;
  double? _progress;
  String _message = '';
  McubootImage? _image;
  String? _deviceId;
  bool _cancelled = false;
  DateTime? _uploadStarted;

  OtaPhase get phase => _phase;
  double? get progress => _progress;
  String get message => _message;
  McubootImage? get image => _image;

  /// The board being updated, so the home page reconnects to the right one.
  String? get deviceId => _deviceId;

  bool get running => _phase == OtaPhase.uploading || _phase == OtaPhase.restarting ||
      _phase == OtaPhase.verifying;

  /// The board restarts at the end of the upload: expect the disconnect.
  bool get expectsReconnect => _phase == OtaPhase.restarting || _phase == OtaPhase.verifying;

  void _set(OtaPhase phase, String message, {double? progress}) {
    _phase = phase;
    _message = message;
    _progress = progress;
    notifyListeners();
  }

  /// Why the update can't start now, or null.
  static String? blockedReason(OpenGutConnection connection, OpenGutStatus? status, McubootImage image) {
    if (!connection.hasSmp) {
      return 'This board\'s firmware cannot be updated over Bluetooth. '
          'Flash 2.0.0 or later once with the DK.';
    }
    if (status?.modeRunning ?? false) return 'Stop the recording, playback or loopback first.';
    return null;
  }

  Future<void> start(OpenGutConnection connection, McubootImage image) async {
    if (running) return;
    _image = image;
    _deviceId = connection.device.remoteId.str;
    _cancelled = false;
    _uploadStarted = DateTime.now();
    _set(OtaPhase.uploading, 'Preparing…', progress: 0);

    // The live views share the radio with the upload.
    try {
      await connection.stopStream();
    } catch (_) {}
    if (connection.hasImu) {
      try {
        await connection.stopImuLive();
      } catch (_) {}
    }

    try {
      final smp = await connection.openSmp();
      await smp.uploadImage(
        image.bytes,
        isCancelled: () => _cancelled,
        onProgress: (sent, total) {
          final secs = DateTime.now().difference(_uploadStarted!).inMilliseconds / 1000;
          final rate = secs > 0 ? sent / 1024 / secs : 0;
          _set(
            OtaPhase.uploading,
            'Sending ${image.version}: ${(sent / 1024).toStringAsFixed(0)} / '
            '${(total / 1024).toStringAsFixed(0)} KB  (${rate.toStringAsFixed(1)} KB/s)',
            progress: (sent / total).clamp(0.0, 1.0),
          );
        },
      );

      final slots = await smp.readImages();
      final fresh = slots.where((s) => s.slot == 1 && s.hash.isNotEmpty).firstOrNull;
      if (fresh == null || FwVersion.tryParse(fresh.version) != image.version) {
        throw SmpException('The board did not keep the uploaded firmware.');
      }
      await smp.testImage(fresh.hash);

      _set(OtaPhase.restarting,
          'Installing ${image.version}. The board restarts and swaps the firmware '
          '(about 30 s, LEDs off). Keep it powered.');
      await smp.reset();
    } on SmpException catch (e) {
      _set(OtaPhase.failed,
          _cancelled ? 'Update cancelled. The board keeps its current firmware.' : '$e');
    } catch (e) {
      _set(OtaPhase.failed, 'Update failed: $e. The board keeps its current firmware.');
    }
  }

  /// Stops an upload; safe, the running firmware is untouched until the reset.
  void cancel() {
    if (_phase == OtaPhase.uploading) _cancelled = true;
  }

  /// Called by the home page when reconnecting failed for good.
  void reconnectFailed() {
    _set(OtaPhase.failed,
        'The board did not come back after restarting. Turn it off and on, then '
        'connect and check its firmware version here.');
  }

  /// After the reconnect: is the new image running and confirmed?
  Future<void> verify(OpenGutConnection connection) async {
    final image = _image;
    if (image == null || !expectsReconnect) return;
    _set(OtaPhase.verifying, 'Checking that the new firmware started…');

    final deadline = DateTime.now().add(const Duration(seconds: 40));
    try {
      final smp = await connection.openSmp();
      while (DateTime.now().isBefore(deadline)) {
        final running = (await smp.readImages()).where((s) => s.active).firstOrNull;
        final version = FwVersion.tryParse(running?.version);
        if (version != image.version) {
          _set(OtaPhase.failed,
              'The board is running ${version ?? 'an unknown version'}, not ${image.version}: '
              'the new firmware did not start, so the board went back to its previous one.');
          return;
        }
        if (running!.confirmed) {
          _set(OtaPhase.done, 'Updated to ${image.version}.');
          return;
        }
        await Future.delayed(const Duration(seconds: 2));
      }
      _set(OtaPhase.failed,
          '${image.version} is running but has not confirmed itself; it will roll back at '
          'the next restart.');
    } catch (e) {
      // A disconnect here usually means the test boot failed and the board
      // is rolling back; the home page reconnects and calls verify again.
      if (connection.device.isConnected) {
        _set(OtaPhase.failed, 'Could not check the new firmware: $e');
      }
    }
  }

  /// Back to idle after done/failed.
  void clear() {
    if (running) return;
    _image = null;
    _deviceId = null;
    _set(OtaPhase.idle, '');
  }
}

@visibleForTesting
Uint8List fakeImageHeader(FwVersion v, {int imageSize = 0, int headerSize = 32}) {
  final b = ByteData(headerSize + imageSize)
    ..setUint32(0, McubootImage.magic, Endian.little)
    ..setUint16(8, headerSize, Endian.little)
    ..setUint32(12, imageSize, Endian.little)
    ..setUint8(20, v.major)
    ..setUint8(21, v.minor)
    ..setUint16(22, v.revision, Endian.little)
    ..setUint32(24, v.build, Endian.little);
  return b.buffer.asUint8List();
}
