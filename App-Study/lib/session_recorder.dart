import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

/// Result of offering a block to a [SessionRecorder].
enum WriteResult { written, duplicate }

/// Writes one device recording session to disk.
///
/// Two files per session, named after the device's session ID:
///   session_<id>.pcm   raw audio: signed 16-bit little-endian, mono.
///                      Missing blocks are filled with silence so the
///                      file's timeline stays exact (sample n is always at
///                      n / sampleRate seconds after the first block).
///   session_<id>.json  metadata: sample rate, first block index and time,
///                      and a list of every gap [firstMissingIdx, count].
///
/// The .pcm opens directly in Audacity (File > Import > Raw Data:
/// Signed 16-bit PCM, little-endian, 1 channel, 16000 Hz).
///
/// Re-opening an existing session (app restart mid-recording) continues
/// the same files and skips blocks that were already written.
class SessionRecorder {
  SessionRecorder._(
    this.session,
    this.pcmFile,
    this.metaFile,
    this._raf, {
    required this.sampleRate,
    required this.blockSamples,
  });

  final int session;
  final File pcmFile;
  final File metaFile;
  final int sampleRate;
  final int blockSamples;
  final RandomAccessFile _raf;

  int? firstIdx;
  int nextIdx = 0;
  int blocksWritten = 0;
  int gapBlocks = 0;
  int? firstTimeMs;
  bool timeIsUnix = false;
  final List<List<int>> gaps = [];
  bool _dirty = false;

  int get blockBytes => blockSamples * 2;
  int get blockMs => blockSamples * 1000 ~/ sampleRate;
  String get sessionHex => session.toRadixString(16).padLeft(8, '0');

  static Future<SessionRecorder> open(
    Directory dir,
    int session, {
    required int sampleRate,
    required int blockSamples,
  }) async {
    await dir.create(recursive: true);
    final name = 'session_${session.toRadixString(16).padLeft(8, '0')}';
    final pcm = File('${dir.path}/$name.pcm');
    final meta = File('${dir.path}/$name.json');
    final raf = await pcm.open(mode: FileMode.append);

    final rec = SessionRecorder._(session, pcm, meta, raf,
        sampleRate: sampleRate, blockSamples: blockSamples);

    if (await meta.exists()) {
      try {
        final m = jsonDecode(await meta.readAsString()) as Map<String, dynamic>;
        rec.firstIdx = m['first_block_idx'] as int?;
        rec.nextIdx = (m['next_block_idx'] as int?) ?? 0;
        rec.blocksWritten = (m['blocks_written'] as int?) ?? 0;
        rec.gapBlocks = (m['gap_blocks'] as int?) ?? 0;
        rec.firstTimeMs = m['first_block_time_ms'] as int?;
        rec.timeIsUnix = (m['time_is_unix'] as bool?) ?? false;
        for (final g in (m['gaps'] as List? ?? const [])) {
          rec.gaps.add(List<int>.from(g as List));
        }
      } catch (_) {
        // Corrupt metadata: fall back to the file length.
      }
    }

    // The .pcm length is the ground truth for how far we got.
    final length = await raf.length();
    if (rec.firstIdx != null) {
      rec.nextIdx = rec.firstIdx! + length ~/ rec.blockBytes;
    }
    return rec;
  }

  /// Write one block. Blocks already written are reported as duplicates.
  Future<WriteResult> writeBlock(
      int idx, Uint8List pcm, int timeMs, bool isUnix) async {
    if (firstIdx == null) {
      firstIdx = idx;
      nextIdx = idx;
    }
    if (idx < nextIdx) return WriteResult.duplicate;

    if (idx > nextIdx) {
      final missing = idx - nextIdx;
      gaps.add([nextIdx, missing]);
      gapBlocks += missing;
      // Fill with silence in chunks so a long gap doesn't allocate a lot.
      final chunk = Uint8List(blockBytes * 64);
      var remaining = missing * blockBytes;
      while (remaining > 0) {
        final n = remaining < chunk.length ? remaining : chunk.length;
        await _raf.writeFrom(chunk, 0, n);
        remaining -= n;
      }
    }

    await _raf.writeFrom(pcm);
    nextIdx = idx + 1;
    blocksWritten++;

    // Anchor the timeline to the first block; upgrade to Unix time as soon
    // as a Unix-stamped block arrives.
    final anchored = timeMs - (idx - firstIdx!) * blockMs;
    if (firstTimeMs == null || (isUnix && !timeIsUnix)) {
      firstTimeMs = anchored;
      timeIsUnix = isUnix;
    }

    _dirty = true;
    return WriteResult.written;
  }

  /// Flush audio to storage and rewrite the metadata. Only after this
  /// completes may the blocks be acknowledged to the device.
  Future<void> flush() async {
    if (!_dirty) return;
    await _raf.flush();
    final tmp = File('${metaFile.path}.tmp');
    await tmp.writeAsString(jsonEncode({
      'session': sessionHex,
      'format': 's16le mono',
      'sample_rate': sampleRate,
      'block_samples': blockSamples,
      'first_block_idx': firstIdx,
      'next_block_idx': nextIdx,
      'first_block_time_ms': firstTimeMs,
      'time_is_unix': timeIsUnix,
      'blocks_written': blocksWritten,
      'gap_blocks': gapBlocks,
      'gaps': gaps,
    }), flush: true);
    await tmp.rename(metaFile.path);
    _dirty = false;
  }

  Future<void> close() async {
    await flush();
    await _raf.close();
  }
}