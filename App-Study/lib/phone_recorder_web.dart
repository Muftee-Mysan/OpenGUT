import 'dart:convert';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:web/web.dart' as web;

/// Browser version of the recorder (see phone_recorder.dart).
///
/// A web page can't keep writing to a file in the background, so the
/// received audio is kept in memory (8 kHz stereo = about 115 MB per hour)
/// and, when the recording stops, downloaded as a WAV file plus a JSON
/// summary (same content as on the phone). Keep the tab open while
/// recording.

/// Recordings downloaded in this browser tab, newest first.
final ValueNotifier<List<String>> downloadedRecordings = ValueNotifier(const []);

class PhoneRecorder {
  final String fileName;
  final int sampleRate;
  final int channels;
  final String source;
  final DateTime startedAt;

  // Audio in blocks of ~1 MB (one Blob part each).
  final List<Uint8List> _blocks = [];
  final BytesBuilder _buf = BytesBuilder(copy: false);
  static const int _blockBytes = 1024 * 1024;

  int _framesWritten = 0;
  int _framesLost = 0;
  final List<Map<String, int>> _gaps = [];
  final List<Map<String, Object>> _detections = [];
  bool _closed = false;

  static const int _maxGapFrames = 10 * 60 * 16000; // ignore absurd jumps
  static const int _maxGapsListed = 2000;

  PhoneRecorder._(this.fileName, this.sampleRate, this.channels, this.source)
      : startedAt = DateTime.now();

  static Future<PhoneRecorder> start({
    required int sampleRate,
    required int channels,
    String source = 'BLE',
  }) async {
    return PhoneRecorder._('${_fileStem(DateTime.now())}.wav', sampleRate, channels, source);
  }

  int get framesWritten => _framesWritten;
  int get framesLost => _framesLost;

  Duration get duration =>
      Duration(microseconds: (_framesWritten * 1000000) ~/ sampleRate);

  void addFrames(List<Int16List> chans) {
    if (_closed || chans.isEmpty) return;
    final n = chans[0].length;
    final bytes = Uint8List(n * channels * 2);
    final view = ByteData.sublistView(bytes);
    for (int i = 0; i < n; i++) {
      for (int c = 0; c < channels; c++) {
        view.setInt16((i * channels + c) * 2, chans[c][i], Endian.little);
      }
    }
    _framesWritten += n;
    _append(bytes);
  }

  void addSilence(int frames) {
    if (_closed || frames <= 0 || frames > _maxGapFrames) return;
    if (_gaps.length < _maxGapsListed) {
      _gaps.add({'atFrame': _framesWritten, 'frames': frames});
    }
    _framesLost += frames;
    _framesWritten += frames;
    int left = frames;
    const chunkFrames = 8000;
    while (left > 0) {
      final n = left < chunkFrames ? left : chunkFrames;
      _append(Uint8List(n * channels * 2));
      left -= n;
    }
  }

  void addDetection(Map<String, Object> result) {
    if (_closed || _detections.length >= 20000) return;
    _detections.add({...result, 'atAudioFrame': _framesWritten});
  }

  /// Downloads the WAV and its JSON summary. Returns the file name, or null
  /// if no audio arrived.
  Future<String?> stop() async {
    if (_closed) return null;
    _closed = true;
    if (_buf.isNotEmpty) _blocks.add(_buf.takeBytes());
    if (_framesWritten == 0) return null;

    final dataBytes = _framesWritten * channels * 2;
    final parts = <JSAny>[_wavHeader(dataBytes).toJS, for (final b in _blocks) b.toJS];
    _download(web.Blob(parts.toJS, web.BlobPropertyBag(type: 'audio/wav')), fileName);
    _blocks.clear();

    final summary = <String, Object?>{
      'file': fileName,
      'startedAt': startedAt.toIso8601String(),
      'source': source,
      'sampleRate': sampleRate,
      'channels': channels,
      'bitsPerSample': 16,
      'durationSeconds': _framesWritten / sampleRate,
      'framesWritten': _framesWritten,
      'framesLost': _framesLost,
      'lostPercent': 100 * _framesLost / _framesWritten,
      'gaps': _gaps,
      'gapsListTruncated': _gaps.length >= _maxGapsListed,
      'detections': _detections,
    };
    final json = utf8.encode(const JsonEncoder.withIndent('  ').convert(summary));
    _download(
      web.Blob(<JSAny>[json.toJS].toJS, web.BlobPropertyBag(type: 'application/json')),
      fileName.replaceAll(RegExp(r'\.wav$'), '.json'),
    );

    downloadedRecordings.value = [fileName, ...downloadedRecordings.value];
    return fileName;
  }

  // ── Internals ────────────────────────────────────────────────────────────

  void _append(Uint8List bytes) {
    _buf.add(bytes);
    if (_buf.length >= _blockBytes) _blocks.add(_buf.takeBytes());
  }

  static void _download(web.Blob blob, String name) {
    final url = web.URL.createObjectURL(blob);
    final link = web.HTMLAnchorElement()
      ..href = url
      ..download = name;
    web.document.body!.append(link);
    link.click();
    link.remove();
    // Give the browser time to start the download before freeing it.
    Future.delayed(const Duration(minutes: 1), () => web.URL.revokeObjectURL(url));
  }

  Uint8List _wavHeader(int dataBytes) {
    final h = ByteData(44);
    void ascii(int at, String s) {
      for (int i = 0; i < 4; i++) {
        h.setUint8(at + i, s.codeUnitAt(i));
      }
    }

    ascii(0, 'RIFF');
    h.setUint32(4, 36 + dataBytes, Endian.little);
    ascii(8, 'WAVE');
    ascii(12, 'fmt ');
    h.setUint32(16, 16, Endian.little);
    h.setUint16(20, 1, Endian.little); // PCM
    h.setUint16(22, channels, Endian.little);
    h.setUint32(24, sampleRate, Endian.little);
    h.setUint32(28, sampleRate * channels * 2, Endian.little);
    h.setUint16(32, channels * 2, Endian.little);
    h.setUint16(34, 16, Endian.little);
    ascii(36, 'data');
    h.setUint32(40, dataBytes, Endian.little);
    return h.buffer.asUint8List();
  }

  static String _fileStem(DateTime t) {
    String two(int v) => v.toString().padLeft(2, '0');
    return 'opengut_${t.year}${two(t.month)}${two(t.day)}_'
        '${two(t.hour)}${two(t.minute)}${two(t.second)}';
  }
}
