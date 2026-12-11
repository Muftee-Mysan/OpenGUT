import 'dart:typed_data';

import 'package:cloud_firestore/cloud_firestore.dart';

/// Firestore document that describes the current firmware release.
/// Written by tools/release_firmware.py; read-only for the app.
const String kFirmwareReleaseDoc = 'firmware/latest';

/// Firmware version as MCUboot stores it: major.minor.revision+build.
class FwVersion implements Comparable<FwVersion> {
  final int major, minor, revision, build;

  const FwVersion(this.major, this.minor, this.revision, [this.build = 0]);

  /// Parses "1.3.0", "1.3.0+2" or "v1.3". Returns null if it isn't a version.
  static FwVersion? tryParse(String? text) {
    if (text == null) return null;
    final m = RegExp(r'^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\+(\d+))?')
        .firstMatch(text);
    if (m == null) return null;
    int part(int i) => int.tryParse(m.group(i) ?? '') ?? 0;
    return FwVersion(part(1), part(2), part(3), part(4));
  }

  /// Reads the version from a signed MCUboot image's header, or null if
  /// the bytes aren't an MCUboot image.
  static FwVersion? fromImageHeader(Uint8List image) {
    if (image.length < 32) return null;
    final v = ByteData.sublistView(image);
    if (v.getUint32(0, Endian.little) != kMcubootImageMagic) return null;
    return FwVersion(
      v.getUint8(20),
      v.getUint8(21),
      v.getUint16(22, Endian.little),
      v.getUint32(24, Endian.little),
    );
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
  bool operator ==(Object o) => o is FwVersion && compareTo(o) == 0;

  @override
  int get hashCode => Object.hash(major, minor, revision, build);

  /// "1.3.0", or "1.3.0+2" when the build number is set.
  @override
  String toString() => build == 0 ? '$major.$minor.$revision' : '$major.$minor.$revision+$build';
}

/// First word of every signed MCUboot image.
const int kMcubootImageMagic = 0x96f3b83d;

/// One firmware release, as published in Firestore.
class FirmwareRelease {
  final FwVersion version;

  /// Path of the signed image in Firebase Storage, e.g.
  /// "firmware/opengut-1.3.0.bin".
  final String storagePath;

  /// Lower-case hex SHA-256 of the whole .bin file.
  final String sha256;

  final int sizeBytes;

  /// Zephyr board name the image was built for (must match the device's
  /// Model Number). Empty = don't check.
  final String board;

  final String notes;

  /// When true the app asks more insistently (still never forced).
  final bool mandatory;

  final DateTime? releasedAt;

  const FirmwareRelease({
    required this.version,
    required this.storagePath,
    required this.sha256,
    required this.sizeBytes,
    this.board = '',
    this.notes = '',
    this.mandatory = false,
    this.releasedAt,
  });

  /// Reads the current release. Returns null if none is published or the
  /// document is malformed.
  static Future<FirmwareRelease?> fetchLatest() async {
    final snap = await FirebaseFirestore.instance.doc(kFirmwareReleaseDoc).get();
    final d = snap.data();
    if (d == null) return null;

    final version = FwVersion.tryParse(d['version'] as String?);
    final path = d['storagePath'] as String?;
    final sha = d['sha256'] as String?;
    final size = (d['size'] as num?)?.toInt();
    if (version == null || path == null || sha == null || size == null || size <= 0) {
      return null;
    }

    return FirmwareRelease(
      version: version,
      storagePath: path,
      sha256: sha.toLowerCase(),
      sizeBytes: size,
      board: (d['board'] as String?) ?? '',
      notes: (d['notes'] as String?) ?? '',
      mandatory: (d['mandatory'] as bool?) ?? false,
      releasedAt: (d['releasedAt'] as Timestamp?)?.toDate(),
    );
  }

  /// True if this release should be offered to a device reporting
  /// [deviceVersion] (null = old firmware that doesn't report a version).
  bool isNewerThan(FwVersion? deviceVersion) =>
      deviceVersion == null || version > deviceVersion;

  /// True if the release was built for [deviceBoard] (or either is unknown).
  bool fitsBoard(String? deviceBoard) =>
      board.isEmpty || deviceBoard == null || deviceBoard.isEmpty || board == deviceBoard;
}
