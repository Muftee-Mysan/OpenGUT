import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

/// mcumgr SMP over Bluetooth, in Dart: firmware upload, image list, test
/// mark and reset over the app's existing connection. Ported from Lithira
/// Budvin's smp_client.dart (App-Study, ota-app-control branch).
///
/// SMP packet: 8-byte header + CBOR body.
///   [0] op (0 read, 1 read rsp, 2 write, 3 write rsp)  [1] flags
///   [2..3] body length (big endian)  [4..5] group (big endian)
///   [6] sequence number  [7] command id
///
/// A packet may be larger than one Bluetooth write: the firmware reassembles
/// it (CONFIG_MCUMGR_TRANSPORT_BT_REASSEMBLY) up to the buffer size it
/// reports in "MCUmgr parameters". Bigger packets mean fewer round trips,
/// about 2.5x faster uploads.
final Guid smpServiceUuid = Guid('8d53dc1d-1db7-4cd3-868b-8a527460aa84');
final Guid smpCharUuid = Guid('da2e7828-fbce-4e01-ae9e-261174997c48');

const int _opRead = 0;
const int _opWrite = 2;
const int _groupOs = 0;
const int _groupImage = 1;
const int _cmdImageState = 0;
const int _cmdImageUpload = 1;
const int _cmdOsReset = 5;
const int _cmdOsParams = 6;

/// mcumgr error codes the board sends.
const int smpErrBusy = 10;
const int smpErrNotSupported = 8;

class SmpException implements Exception {
  final String message;
  final int? rc;
  SmpException(this.message, [this.rc]);
  @override
  String toString() => message;
}

/// One image slot as the board reports it.
class SmpImageSlot {
  final int slot;
  final String version;
  final Uint8List hash;
  final bool active;
  final bool confirmed;
  final bool pending;

  const SmpImageSlot(this.slot, this.version, this.hash, this.active, this.confirmed, this.pending);
}

class SmpClient {
  SmpClient._(this._char, int mtu) : _chunk = math.max(20, mtu - 3);

  final BluetoothCharacteristic _char;
  /// Bytes per write: one ATT payload (MTU - 3). Smaller if the link refuses.
  int _chunk;
  StreamSubscription<List<int>>? _sub;
  final _rx = BytesBuilder();
  int _seq = 0;
  int? _waitSeq;
  Completer<Map<dynamic, dynamic>>? _waiting;

  /// Without "MCUmgr parameters" the firmware may not reassemble: one write.
  static const int singleWritePacket = 240;

  /// Largest SMP packet to send; set by [open] from the board's parameters.
  int maxPacket = singleWritePacket;

  /// Finds the SMP characteristic among [services] and turns on its
  /// notifications. [mtu] is the connection's ATT MTU.
  static Future<SmpClient> open(List<BluetoothService> services, int mtu) async {
    for (final s in services) {
      if (s.uuid != smpServiceUuid) continue;
      for (final c in s.characteristics) {
        if (c.uuid == smpCharUuid) {
          final client = SmpClient._(c, mtu);
          client._sub = c.onValueReceived.listen(client._onData);
          await c.setNotifyValue(true);
          await client._readParams();
          return client;
        }
      }
    }
    throw SmpException('This firmware cannot be updated over Bluetooth (no SMP service). '
        'Flash firmware 2.0.0 or later once with the DK.');
  }

  Future<void> close() async {
    await _sub?.cancel();
    _sub = null;
    try {
      await _char.setNotifyValue(false);
    } catch (_) {}
  }

  Future<void> _readParams() async {
    try {
      final rsp = await _request(_opRead, _groupOs, _cmdOsParams, const {},
          timeout: const Duration(seconds: 4));
      final size = rsp['buf_size'];
      if (size is int && size > singleWritePacket) {
        maxPacket = math.min(size, 2048);
      }
    } catch (_) {
      // Older firmware: keep single-write packets.
    }
  }

  // ── Requests ──────────────────────────────────────────────────────────────

  /// Uploads a signed MCUboot image to slot 1. [onProgress] gets (bytes the
  /// board has accepted, total). [isCancelled] is checked between packets.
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
      // Room for data: packet - header - body without data - 2 more bytes of
      // byte-string length once the data is longer than 23 bytes.
      final room = maxPacket - 8 - Cbor.encode(body).length - 2;
      final end = math.min(off + room, image.length);
      body['data'] = Uint8List.sublistView(image, off, end);

      Map<dynamic, dynamic> rsp;
      try {
        rsp = await _request(_opWrite, _groupImage, _cmdImageUpload, body,
            // The first packet erases the slot's first sector(s).
            timeout: Duration(seconds: off == 0 ? 40 : 6));
      } on TimeoutException {
        if (++retries > 4) throw SmpException('The board stopped answering during the upload.');
        continue; // send the same offset again; the board answers with its own
      }
      retries = 0;
      final next = rsp['off'];
      if (next is! int) throw SmpException('Unexpected upload answer from the board.');
      off = next;
      onProgress?.call(off, image.length);
    }
  }

  /// The image slots (0 = running, 1 = received update).
  Future<List<SmpImageSlot>> readImages() async {
    final rsp = await _request(_opRead, _groupImage, _cmdImageState, const {});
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

  /// Marks the image with [hash] for one trial boot ("test"): MCUboot keeps
  /// it only if the new firmware confirms itself (it does once Bluetooth is up).
  Future<void> testImage(Uint8List hash) async {
    await _request(_opWrite, _groupImage, _cmdImageState, {'hash': hash, 'confirm': false});
  }

  /// Restarts the board. The link drops, so a missing answer is fine; a
  /// refusal (a mode is running) is not.
  Future<void> reset() async {
    try {
      await _request(_opWrite, _groupOs, _cmdOsReset, const {}, timeout: const Duration(seconds: 3));
    } on SmpException {
      rethrow;
    } catch (_) {}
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
      // The SMP characteristic takes write-without-response, one ATT payload
      // (MTU - 3) per write; the board reassembles the packet.
      await _writePacket(pkt);
      final rsp = await done.future.timeout(timeout);
      final rc = rsp['rc'] ?? (rsp['err'] is Map ? (rsp['err'] as Map)['rc'] : null);
      if (rc is int && rc != 0) {
        throw SmpException(
            rc == smpErrBusy
                ? 'The board is busy: stop the recording, playback or loopback first.'
                : 'The board refused the request (SMP error $rc).',
            rc);
      }
      return rsp;
    } finally {
      if (identical(_waiting, done)) _waiting = null;
    }
  }

  /// Sends [pkt] in writes of [_chunk] bytes. A browser does not report the
  /// MTU, so the connection guesses; if the link refuses a write that size,
  /// try the next smaller one. Only the first write of a packet can be
  /// refused (the others are the same size or shorter), so nothing has reached
  /// the board yet and the packet starts again.
  Future<void> _writePacket(Uint8List pkt) async {
    while (true) {
      final chunk = _chunk;
      try {
        for (var i = 0; i < pkt.length; i += chunk) {
          await _char.write(Uint8List.sublistView(pkt, i, math.min(i + chunk, pkt.length)),
              withoutResponse: true);
        }
        return;
      } catch (_) {
        // A size that actually splits this write further.
        final smaller = _fallbackChunks.where((c) => c < math.min(chunk, pkt.length));
        if (smaller.isEmpty) rethrow;
        _chunk = smaller.first;
      }
    }
  }

  /// ATT payloads for MTU 247, 185 (iOS / some browsers) and 23.
  static const _fallbackChunks = [244, 182, 20];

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
      waiting.completeError(SmpException('Unreadable answer from the board ($e).'));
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
      b.add([m | 26, (n >> 24) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF]);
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
    final bytes = switch (info) { 24 => 1, 25 => 2, 26 => 4, 27 => 8, _ => -1 };
    if (bytes < 0) throw const FormatException('bad CBOR length');
    var n = 0;
    for (var i = 0; i < bytes; i++) {
      n = n * 256 + d[p++];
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
