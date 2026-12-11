import 'dart:typed_data';
import 'dart:math' as math;
/// A circular buffer of 16-bit PCM samples.
///
/// Sits between the BLE notification stream and two consumers:
///   - Audio playback engine (pulls samples at a fixed rate)
///   - Waveform painter (reads a snapshot for display)
///
/// If the buffer fills up (e.g. playback stalls) the oldest samples
/// are silently overwritten — audio glitches but recording is not affected.
///
/// Usage:
///   final buf = AudioRingBuffer(capacity: 16000 * 2); // 1 sec stereo 16kHz
///   buf.write(decodedSamples);
///   final chunk = buf.read(512);
///   final wave  = buf.waveformSnapshot(200);
class AudioRingBuffer {
  final Int16List _buffer;
  final int capacity;

  int _writeIdx = 0;
  int _readIdx = 0;
  int _count = 0;

  AudioRingBuffer({required this.capacity}) : _buffer = Int16List(capacity);

  /// Number of samples currently in the buffer.
  int get available => _count;

  bool get isEmpty => _count == 0;
  bool get isFull => _count >= capacity;

  /// Write decoded PCM samples into the buffer.
  /// Overwrites oldest data if full (drop-oldest strategy).
  void write(Int16List samples) {
    for (final sample in samples) {
      _buffer[_writeIdx] = sample;
      _writeIdx = (_writeIdx + 1) % capacity;

      if (_count < capacity) {
        _count++;
      } else {
        // Buffer full — advance read pointer to drop oldest sample
        _readIdx = (_readIdx + 1) % capacity;
      }
    }
  }

  /// Copies the newest [out].length samples into [out], oldest first,
  /// without consuming them. If fewer are available, the start of [out]
  /// is filled with silence (so a fresh trace grows in from the right).
  void copyLatest(Int16List out) {
    final n = out.length;
    final actual = n.clamp(0, _count);
    final pad = n - actual;
    out.fillRange(0, pad, 0);
    int idx = (_writeIdx - actual + capacity) % capacity;
    for (int i = 0; i < actual; i++) {
      out[pad + i] = _buffer[idx];
      idx = (idx + 1) % capacity;
    }
  }

  /// Read and consume up to [count] samples from the buffer.
  /// Returns however many are available if fewer than [count] remain.
  Int16List read(int count) {
    final actual = count.clamp(0, _count);
    final output = Int16List(actual);

    for (int i = 0; i < actual; i++) {
      output[i] = _buffer[_readIdx];
      _readIdx = (_readIdx + 1) % capacity;
    }

    _count -= actual;
    return output;
  }

  /// Return the most recent [count] samples normalized to [-1.0, 1.0]
  /// WITHOUT consuming them — safe to call from the waveform painter
  /// while the audio engine keeps reading independently.
  List<double> waveformSnapshot(int count) {
    final actual = count.clamp(0, _count);
    final output = List<double>.filled(actual, 0.0);

    // Walk backwards from write pointer to get the most recent samples
    int idx = (_writeIdx - actual + capacity) % capacity;
    for (int i = 0; i < actual; i++) {
      output[i] = _buffer[idx] / 32768.0;
      idx = (idx + 1) % capacity;
    }

    return output;
  }

  /// Compute RMS level of the most recent [windowSize] samples.
  /// Returns a value in [0.0, 1.0] suitable for a level-meter bar.
  double rmsLevel({int windowSize = 1600}) {
    final actual = windowSize.clamp(0, _count);
    if (actual == 0) return 0.0;

    double sum = 0.0;
    int idx = (_writeIdx - actual + capacity) % capacity;

    for (int i = 0; i < actual; i++) {
      final s = _buffer[idx] / 32768.0;
      sum += s * s;
      idx = (idx + 1) % capacity;
    }

   return math.sqrt(sum / actual).clamp(0.0, 1.0);

  }

  void clear() {
    _writeIdx = 0;
    _readIdx = 0;
    _count = 0;
  }
}