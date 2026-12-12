import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

/// mcumgr SMP over Bluetooth, written in Dart so firmware updates also work
/// in the browser (the mcumgr_flutter plugin only runs on phones).
///
/// Uses the device's existing connection. Implements just what the update
/// needs: image upload, image list, mark for test, and reset.
///
/// SMP packet: 8-byte header + CBOR body.
///   [0] op (0 read, 1 read rsp, 2 write, 3 write rsp)  [1] flags
///   [2..3] body length (big endian)  [4..5] group (big endian)
///   [6] sequence number  [7] command id
const String kSmpServiceUuid = '8d53dc1d-1db7-4cd3-868b-8a527460aa84';
const String kSmpCharUuid = 'da2e7828-fbce-4e01-ae9e-261174997c48';

const int _opRead = 0;
const int _opWrite = 2;
const int _groupOs = 0;
const int _groupImage = 1;
const int _cmdImageState = 0;
const int _cmdImageUpload = 1;
const int _cmdOsReset = 5;

class SmpException implements Exception {
  final String message;
  SmpException(this.message);
  @override
  String toString() => message;
}

/// One image slot as the device reports it.
class SmpImageSlot {
  final int slot;
  final String version;
  final Uint8List hash;
  final bool active;
  final bool confirmed;
  final bool pending;

  SmpImageSlot(this.slot, this.version, this.hash, this.active, this.confirmed, this.pending);
}

class SmpClient {
  SmpClient._(this._char);

  final BluetoothCharacteristic _char;
  StreamSubscription<List<int>>? _sub;
  final _rx = BytesBuilder();
  int _seq = 0;
  int? _waitSeq;
  Completer<Map<dynamic, dynamic>>? _waiting;

  /// Largest SMP packet sent in one write. The firmware negotiates an ATT
  /// MTU of 247 (244-byte writes) and doesn't reassemble split packets.
  static const int maxPacket = 240;

  /// Finds the SMP characteristic on [device] (must be connected) and turns
  /// on its notifications. In the browser the SMP service must be listed in
  /// the scan's webOptionalServices, or it stays hidden.
  static Future<SmpClient> open(BluetoothDevice device) async {
    final services = await device.discoverServices();
    for (final s in services) {
      if (s.uuid.str128.toLowerCase() != kSmpServiceUuid) continue;
      for (final c in s.characteristics) {
        if (c.uuid.str128.toLowerCase() == kSmpCharUuid) {
          final client = SmpClient._(c);
          client._sub = c.onValueReceived.listen(client._onData);
          // Older flutter_blue_plus versions turn notifications on in the
          // browser but then time out waiting for a confirmation Web
          // Bluetooth never sends. They already work, so that's not an error.
          try {
            await c.setNotifyValue(true, timeout: 2);
          } catch (e) {
            if (!'$e'.contains('Timed out')) rethrow;
          }
          return client;
        }
      }
    }
    throw SmpException('The device has no firmware-update service (SMP).');
  }

  Future<void> close() async {
    await _sub?.cancel();
    _sub = null;
    try {
      await _char.setNotifyValue(false);
    } catch (_) {}
  }

  // ── Requests ──────────────────────────────────────────────────────────────

  /// Uploads a signed MCUboot image to the spare slot. [onProgress] gets
  /// (bytes accepted by the device, total). [isCancelled] is checked
  /// between chunks.
  Future<void> uploadImage(
    Uint8List image, {
    void Function(int sent, int total)? onProgress,
    bool Function()? isCancelled,
  }) async {
    final sha = Uint8List.fromList(sha256.convert(image).bytes);
    var off = 0;
    var retries = 0;

    while (off < image.length) {
      if (isCancelled?.call() ?? false) throw SmpException('cancelled');

      final Map<String, Object> body = off == 0
          ? {'image': 0, 'len': image.length, 'off': 0, 'sha': sha, 'data': Uint8List(0)}
          : {'off': off, 'data': Uint8List(0)};
      // Room for data: packet - header - body without data - 2-byte length.
      final room = maxPacket - 8 - Cbor.encode(body).length - 2;
      final end = (off + room).clamp(0, image.length);
      body['data'] = Uint8List.sublistView(image, off, end);

      Map<dynamic, dynamic> rsp;
      try {
        rsp = await _request(_opWrite, _groupImage, _cmdImageUpload, body,
            timeout: const Duration(seconds: 5));
      } on TimeoutException {
        if (++retries > 4) throw SmpException('the device stopped answering during the upload');
        continue; // send the same offset again; the device answers with its own
      }
      retries = 0;
      final next = rsp['off'];
      if (next is! int) throw SmpException('unexpected upload answer from the device');
      off = next;
      onProgress?.call(off, image.length);
    }
  }

  /// The image slots (0 = running, 1 = spare / new).
  Future<List<SmpImageSlot>> readImages() async {
    final rsp = await _request(_opRead, _groupImage, _cmdImageState, const {});
    return _slots(rsp);
  }

  /// Marks the image with [hash] to be tried once on the next reset
  /// ("test"); it is only kept if the new firmware confirms itself.
  Future<void> testImage(Uint8List hash) async {
    await _request(_opWrite, _groupImage, _cmdImageState, {'hash': hash, 'confirm': false});
  }

  /// Restarts the device. The link drops, so a missing answer is fine.
  Future<void> reset() async {
    try {
      await _request(_opWrite, _groupOs, _cmdOsReset, const {},
          timeout: const Duration(seconds: 3));
    } catch (_) {}
  }

  List<SmpImageSlot> _slots(Map<dynamic, dynamic> rsp) {
    final images = rsp['images'];
    if (images is! List) return const [];
    return [
      for (final i in images)
        if (i is Map)
          SmpImageSlot(
            (i['slot'] as int?) ?? 0,
            (i['version'] as String?) ?? '',
            i['hash'] is Uint8List ? i['hash'] as Uint8List : Uint8List(0),
            i['active'] == true,
            i['confirmed'] == true,
            i['pending'] == true,
          ),
    ];
  }

  Future<Map<dynamic, dynamic>> _request(int op, int group, int id, Map<String, Object> body,
      {Duration timeout = const Duration(seconds: 8)}) async {
    final payload = Cbor.encode(body);
    final seq = _seq = (_seq + 1) & 0xFF;
    final pkt = Uint8List(8 + payload.length)
      ..[0] = op
      ..[1] = 0
      ..[2] = payload.length >> 8
      ..[3] = payload.length & 0xFF
      ..[4] = group >> 8
      ..[5] = group & 0xFF
      ..[6] = seq
      ..[7] = id;
    pkt.setRange(8, pkt.length, payload);

    final done = Completer<Map<dynamic, dynamic>>();
    _waiting = done;
    _waitSeq = seq;
    _rx.clear();
    try {
      // The SMP characteristic only accepts write-without-response.
      await _char.write(pkt, withoutResponse: true);
      final rsp = await done.future.timeout(timeout);
      final rc = rsp['rc'] ?? (rsp['err'] is Map ? (rsp['err'] as Map)['rc'] : null);
      if (rc is int && rc != 0) throw SmpException('the device refused the request (SMP error $rc)');
      return rsp;
    } finally {
      if (identical(_waiting, done)) _waiting = null;
    }
  }

  /// Notifications: one response, possibly split over several.
  void _onData(List<int> value) {
    _rx.add(value);
    final buf = _rx.toBytes();
    if (buf.length < 8) return;
    final len = (buf[2] << 8) | buf[3];
    if (buf.length < 8 + len) return; // wait for the rest
    _rx.clear();

    final waiting = _waiting;
    if (waiting == null || waiting.isCompleted || buf[6] != _waitSeq) return;
    try {
      final body = Cbor.decode(Uint8List.sublistView(buf, 8, 8 + len));
      waiting.complete(body is Map ? body : <dynamic, dynamic>{});
    } catch (e) {
      waiting.completeError(SmpException('unreadable answer from the device ($e)'));
    }
  }
}

/// Minimal CBOR (RFC 8949) for SMP: ints, byte/text strings, lists, maps,
/// booleans, null; decodes indefinite-length items (Zephyr's zcbor uses them).
class Cbor {
  static Uint8List encode(Object? value) {
    final b = BytesBuilder();
    _enc(b, value);
    return b.toBytes();
  }

  static void _head(BytesBuilder b, int major, int n) {
    final m = major << 5;
    if (n < 24) {
      b.addByte(m | n);
    } else if (n < 0x100) {
      b.add([m | 24, n]);
    } else if (n < 0x10000) {
      b.add([m | 25, n >> 8, n & 0xFF]);
    } else {
      b.add([m | 26, (n ~/ 0x1000000) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF]);
    }
  }

  static void _enc(BytesBuilder b, Object? v) {
    if (v == null) {
      b.addByte(0xF6);
    } else if (v is bool) {
      b.addByte(v ? 0xF5 : 0xF4);
    } else if (v is int) {
      v >= 0 ? _head(b, 0, v) : _head(b, 1, -1 - v);
    } else if (v is Uint8List) {
      _head(b, 2, v.length);
      b.add(v);
    } else if (v is String) {
      final s = utf8.encode(v);
      _head(b, 3, s.length);
      b.add(s);
    } else if (v is List) {
      _head(b, 4, v.length);
      for (final e in v) {
        _enc(b, e);
      }
    } else if (v is Map) {
      _head(b, 5, v.length);
      v.forEach((k, e) {
        _enc(b, k);
        _enc(b, e);
      });
    } else {
      throw ArgumentError('CBOR: unsupported ${v.runtimeType}');
    }
  }

  static Object? decode(Uint8List data) => _Decoder(data).next();
}

class _Decoder {
  _Decoder(this.d);
  final Uint8List d;
  int p = 0;

  static const _break = Object();

  int _arg(int info) {
    if (info < 24) return info;
    var n = 0;
    final bytes = info == 24 ? 1 : info == 25 ? 2 : info == 26 ? 4 : info == 27 ? 8 : -1;
    if (bytes < 0) throw const FormatException('bad CBOR length');
    for (var i = 0; i < bytes; i++) {
      n = n * 256 + d[p++]; // not <<: the browser's bit operations are 32-bit
    }
    return n;
  }

  Object? next() {
    final ib = d[p++];
    if (ib == 0xFF) return _break;
    final major = ib >> 5;
    final info = ib & 0x1F;
    final indefinite = info == 31;

    switch (major) {
      case 0:
        return _arg(info);
      case 1:
        return -1 - _arg(info);
      case 2:
      case 3:
        final bytes = BytesBuilder();
        if (indefinite) {
          while (true) {
            final part = next();
            if (identical(part, _break)) break;
            bytes.add(part is String ? utf8.encode(part) : part as Uint8List);
          }
        } else {
          final n = _arg(info);
          bytes.add(Uint8List.sublistView(d, p, p + n));
          p += n;
        }
        final out = bytes.toBytes();
        return major == 2 ? out : utf8.decode(out, allowMalformed: true);
      case 4:
        final list = <Object?>[];
        if (indefinite) {
          while (true) {
            final e = next();
            if (identical(e, _break)) break;
            list.add(e);
          }
        } else {
          for (var n = _arg(info); n > 0; n--) {
            list.add(next());
          }
        }
        return list;
      case 5:
        final map = <dynamic, dynamic>{};
        if (indefinite) {
          while (true) {
            final k = next();
            if (identical(k, _break)) break;
            map[k] = next();
          }
        } else {
          for (var n = _arg(info); n > 0; n--) {
            final k = next();
            map[k] = next();
          }
        }
        return map;
      case 6:
        _arg(info); // tag: ignore, return the tagged item
        return next();
      default: // 7: simple values and floats
        switch (info) {
          case 20:
            return false;
          case 21:
            return true;
          case 22:
          case 23:
            return null;
          case 25:
            p += 2;
            return 0.0; // half floats aren't used by SMP
          case 26:
            final f = ByteData.sublistView(d, p, p + 4).getFloat32(0);
            p += 4;
            return f;
          case 27:
            final f = ByteData.sublistView(d, p, p + 8).getFloat64(0);
            p += 8;
            return f;
          default:
            return null;
        }
    }
  }
}
