import 'dart:typed_data';

import 'opengut_ble.dart';

/// Rolling stereo buffer for the live view. Missing packets (detected from the
/// packet's frame counter) are filled with silence so the time axis stays true.
class StereoRingBuffer {
  final int capacity;
  final Int16List left;
  final Int16List right;

  int _writeIndex = 0;
  int _filled = 0;
  int? _expectedFrame;

  /// Incremented on every change, so the UI only repaints when needed.
  int version = 0;
  int receivedFrames = 0;
  int lostFrames = 0;

  StereoRingBuffer({int seconds = 5})
      : capacity = kStreamSampleRate * seconds,
        left = Int16List(kStreamSampleRate * seconds),
        right = Int16List(kStreamSampleRate * seconds);

  int get length => _filled;

  void clear() {
    left.fillRange(0, capacity, 0);
    right.fillRange(0, capacity, 0);
    _writeIndex = 0;
    _filled = 0;
    _expectedFrame = null;
    receivedFrames = 0;
    lostFrames = 0;
    version++;
  }

  void addPacket(AudioPacket packet) {
    final expected = _expectedFrame;

    // A smaller counter means the board restarted its stream: just continue.
    if (expected != null && packet.firstFrame > expected) {
      final gap = packet.firstFrame - expected;
      lostFrames += gap;
      _pushSilence(gap < capacity ? gap : capacity);
    }

    final samples = packet.interleaved;
    for (var i = 0; i + 1 < samples.length; i += 2) {
      _push(samples[i], samples[i + 1]);
    }

    receivedFrames += packet.frameCount;
    _expectedFrame = packet.firstFrame + packet.frameCount;
    version++;
  }

  void _pushSilence(int frames) {
    for (var i = 0; i < frames; i++) {
      _push(0, 0);
    }
  }

  void _push(int l, int r) {
    left[_writeIndex] = l;
    right[_writeIndex] = r;
    _writeIndex = (_writeIndex + 1) % capacity;
    if (_filled < capacity) {
      _filled++;
    }
  }

  /// Sample [i] of a channel, where 0 is the oldest of the last [capacity] frames.
  int sampleAt(Int16List channel, int i) {
    final oldest = _filled < capacity ? 0 : _writeIndex;
    final offset = capacity - _filled; // left-pad with silence until the buffer fills
    if (i < offset) {
      return 0;
    }
    return channel[(oldest + i - offset) % capacity];
  }
}
