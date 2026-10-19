import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'audio_buffer.dart';

/// Draws one channel of the rolling buffer as a min/max envelope per pixel
/// column, so 20 000 samples render cheaply. Oldest audio on the left.
class WaveformPainter extends CustomPainter {
  final StereoRingBuffer buffer;
  final Int16List channel;
  final Color color;
  /// Vertical zoom: 1 shows the full 16-bit range, 8 shows ±1/8 of it, and so on.
  final int zoom;
  final int version;

  WaveformPainter({
    required this.buffer,
    required this.channel,
    required this.color,
    required this.zoom,
    required this.version,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final mid = size.height / 2;
    final columns = math.max(1, size.width.floor());
    final perColumn = buffer.capacity / columns;
    final mins = Int16List(columns);
    final maxs = Int16List(columns);

    for (var x = 0; x < columns; x++) {
      final start = (x * perColumn).floor();
      final end = math.max(start + 1, ((x + 1) * perColumn).floor());
      var lo = 32767;
      var hi = -32768;
      for (var i = start; i < end && i < buffer.capacity; i++) {
        final s = buffer.sampleAt(channel, i);
        if (s < lo) lo = s;
        if (s > hi) hi = s;
      }
      mins[x] = lo;
      maxs[x] = hi;
    }

    // Fixed scale: quiet stays flat, loud stays loud. Peaks beyond it are clipped to the edge.
    final fullScale = 32768.0 / zoom;
    final scale = (size.height / 2) / fullScale;

    canvas.drawLine(
      Offset(0, mid),
      Offset(size.width, mid),
      Paint()
        ..color = color.withValues(alpha: 0.25)
        ..strokeWidth = 1,
    );

    final wave = Paint()
      ..color = color
      ..strokeWidth = 1;
    for (var x = 0; x < columns; x++) {
      final top = (mid - maxs[x] * scale).clamp(0.0, size.height);
      final bottom = math.max((mid - mins[x] * scale).clamp(0.0, size.height), top + 1);
      canvas.drawLine(Offset(x + 0.5, top), Offset(x + 0.5, bottom), wave);
    }
  }

  @override
  bool shouldRepaint(WaveformPainter old) => old.version != version || old.zoom != zoom;
}
