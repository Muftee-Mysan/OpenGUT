import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:path_provider/path_provider.dart';

/// Saves the decoded BLE audio stream to a WAV file on the phone.
///
/// The file holds exactly the samples the app received (16-bit PCM at the
/// stream's sample rate, stereo L/R), so it is a bit-exact copy of what the
/// firmware sent. Audio that never arrived is written as silence, so the
/// file's timeline stays correct; every such gap is listed in a JSON file
/// saved next to the WAV (same name, `.json`).
///
/// Writing is streamed in ~32 KB chunks, so long recordings don't build up
/// in memory. The WAV header is completed when [stop] is called; a file
/// from a session that crashed before [stop] still has its audio, only its
/// header length is wrong (most audio tools recover it).
class PhoneRecorder {
  final File file;
  final int sampleRate;
  final int channels;
  final String source;
  final DateTime startedAt;

  late final Future<RandomAccessFile> _open;
  Future<void> _chain = Future.value();
  final BytesBuilder _buf = BytesBuilder(copy: false);

  int _framesWritten = 0;
  int _framesLost = 0;
  final List<Map<String, int>> _gaps = [];
  final List<Map<String, Object>> _detections = [];
  bool _closed = false;
  Object? _error;

  static const int _flushBytes = 32 * 1024;
  static const int _maxGapFrames = 10 * 60 * 16000; // ignore absurd jumps
  static const int _maxGapsListed = 2000;

  PhoneRecorder._(this.file, this.sampleRate, this.channels, this.source)
      : startedAt = DateTime.now() {
    _open = file.open(mode: FileMode.write).then((raf) async {
      await raf.writeFrom(_wavHeader(0));
      return raf;
    });
    _chain = _open.then((_) {}, onError: (Object e) {
      _error ??= e;
    });
  }

  /// Starts a new recording file in [recordingsDirectory].
  static Future<PhoneRecorder> start({
    required int sampleRate,
    required int channels,
    String source = 'BLE',
  }) async {
    final dir = await recordingsDirectory();
    final file = File('${dir.path}/${_fileStem(DateTime.now())}.wav');
    return PhoneRecorder._(file, sampleRate, channels, source);
  }

  /// Folder that holds the recordings.
  /// Android: the app's external files folder, reachable over USB at
  ///   Android/data/<package name>/files/recordings
  /// iOS: the app's Documents folder (visible in the Files app if
  ///   UIFileSharingEnabled is set in Info.plist).
  static Future<Directory> recordingsDirectory() async {
    Directory? base;
    if (Platform.isAndroid) {
      base = await getExternalStorageDirectory();
    }
    base ??= await getApplicationDocumentsDirectory();
    final dir = Directory('${base.path}/recordings');
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    return dir;
  }

  /// File name, e.g. opengut_20261209_143000.wav
  String get fileName => file.uri.pathSegments.last;

  int get framesWritten => _framesWritten;
  int get framesLost => _framesLost;
  Object? get error => _error;

  Duration get duration =>
      Duration(microseconds: (_framesWritten * 1000000) ~/ sampleRate);

  /// Appends one decoded packet (one sample list per channel).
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

  /// Writes [frames] of silence for audio that never arrived.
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

  /// Records one bowel-sound model result from the board (saved in the
  /// JSON summary, with the audio position it arrived at).
  void addDetection(Map<String, Object> result) {
    if (_closed || _detections.length >= 20000) return;
    _detections.add({...result, 'atAudioFrame': _framesWritten});
  }

  /// Finishes the file: writes the remaining audio, fixes the WAV header
  /// and saves the JSON summary. Returns the file name, or null if no audio
  /// arrived (the empty files are then removed).
  Future<String?> stop() async {
    if (_closed) return null;
    _closed = true;
    _flush();
    await _chain;

    try {
      final raf = await _open;
      await raf.setPosition(0);
      await raf.writeFrom(_wavHeader(_framesWritten * channels * 2));
      await raf.close();
    } catch (e) {
      _error ??= e;
    }

    final summary = <String, Object?>{
      'file': file.uri.pathSegments.last,
      'startedAt': startedAt.toIso8601String(),
      'source': source,
      'sampleRate': sampleRate,
      'channels': channels,
      'bitsPerSample': 16,
      'durationSeconds': _framesWritten / sampleRate,
      'framesWritten': _framesWritten,
      'framesLost': _framesLost,
      'lostPercent': _framesWritten == 0 ? 0 : 100 * _framesLost / _framesWritten,
      'gaps': _gaps,
      'gapsListTruncated': _gaps.length >= _maxGapsListed,
      'detections': _detections,
      if (_error != null) 'error': _error.toString(),
    };
    try {
      await File(file.path.replaceAll(RegExp(r'\.wav$'), '.json'))
          .writeAsString(const JsonEncoder.withIndent('  ').convert(summary));
    } catch (_) {}

    if (_framesWritten == 0) {
      // Nothing arrived: don't leave an empty file behind.
      try {
        await file.delete();
        final meta = File(file.path.replaceAll(RegExp(r'\.wav$'), '.json'));
        if (await meta.exists()) await meta.delete();
      } catch (_) {}
      return null;
    }
    return fileName;
  }

  // ── Internals ────────────────────────────────────────────────────────────

  void _append(Uint8List bytes) {
    _buf.add(bytes);
    if (_buf.length >= _flushBytes) _flush();
  }

  void _flush() {
    if (_buf.isEmpty) return;
    final bytes = _buf.takeBytes();
    _chain = _chain.then((_) async {
      if (_error != null) return;
      final raf = await _open;
      await raf.writeFrom(bytes);
    }).catchError((Object e) {
      _error ??= e;
    });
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
    h.setUint32(16, 16, Endian.little); // fmt chunk size
    h.setUint16(20, 1, Endian.little); // PCM
    h.setUint16(22, channels, Endian.little);
    h.setUint32(24, sampleRate, Endian.little);
    h.setUint32(28, sampleRate * channels * 2, Endian.little); // byte rate
    h.setUint16(32, channels * 2, Endian.little); // block align
    h.setUint16(34, 16, Endian.little); // bits per sample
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

/// Basic facts about a saved recording, for the recordings list.
class SavedRecording {
  final File file;
  final DateTime modified;
  final int bytes;
  final int sampleRate;
  final int channels;
  final int framesLost;

  SavedRecording(this.file, this.modified, this.bytes, this.sampleRate,
      this.channels, this.framesLost);

  String get name => file.uri.pathSegments.last;

  Duration get duration {
    final frameBytes = channels * 2;
    if (sampleRate == 0 || frameBytes == 0 || bytes <= 44) return Duration.zero;
    final frames = (bytes - 44) ~/ frameBytes;
    return Duration(microseconds: frames * 1000000 ~/ sampleRate);
  }

  /// Lists saved WAV files, newest first.
  static Future<List<SavedRecording>> list() async {
    final dir = await PhoneRecorder.recordingsDirectory();
    final out = <SavedRecording>[];
    await for (final e in dir.list()) {
      if (e is! File || !e.path.toLowerCase().endsWith('.wav')) continue;
      try {
        final stat = await e.stat();
        final raf = await e.open();
        final head = await raf.read(44);
        await raf.close();
        int rate = 0, ch = 0;
        if (head.length >= 44) {
          final v = ByteData.sublistView(head);
          ch = v.getUint16(22, Endian.little);
          rate = v.getUint32(24, Endian.little);
        }
        int lost = 0;
        final meta = File(e.path.replaceAll(RegExp(r'\.wav$'), '.json'));
        if (await meta.exists()) {
          final j = jsonDecode(await meta.readAsString());
          if (j is Map && j['framesLost'] is int) lost = j['framesLost'] as int;
        }
        out.add(SavedRecording(e, stat.modified, stat.size, rate, ch, lost));
      } catch (_) {
        // Skip files that can't be read.
      }
    }
    out.sort((a, b) => b.modified.compareTo(a.modified));
    return out;
  }

  /// Deletes the WAV and its JSON summary.
  Future<void> delete() async {
    final meta = File(file.path.replaceAll(RegExp(r'\.wav$'), '.json'));
    if (await meta.exists()) await meta.delete();
    if (await file.exists()) await file.delete();
  }
}