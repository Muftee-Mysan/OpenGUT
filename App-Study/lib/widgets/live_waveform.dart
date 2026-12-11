import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';

/// One microphone channel as a min/max envelope per pixel column, so a
/// few seconds of audio draw cheaply (same style as the OpenGUT Live app).
/// Oldest audio on the left, newest on the right.
class LiveWaveformPainter extends CustomPainter {
  /// The samples to draw, oldest first.
  final Int16List samples;
  final Color color;

  /// Vertical zoom: 1 shows the full 16-bit range, 8 shows ±1/8 of it.
  final int zoom;

  /// Changes whenever [samples] has new audio, so painting only happens then.
  final int version;

  LiveWaveformPainter({
    required this.samples,
    required this.color,
    required this.zoom,
    required this.version,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final mid = size.height / 2;
    final columns = math.max(1, size.width.floor());
    final perColumn = samples.length / columns;

    // Fixed scale: quiet stays flat, loud stays loud; peaks beyond it clip.
    final fullScale = 32768.0 / zoom;
    final scale = (size.height / 2) / fullScale;

    canvas.drawLine(
      Offset(0, mid),
      Offset(size.width, mid),
      Paint()
        ..color = color.withValues(alpha: 0.25)
        ..strokeWidth = 1,
    );

    if (samples.isEmpty) return;

    final wave = Paint()
      ..color = color
      ..strokeWidth = 1;

    for (var x = 0; x < columns; x++) {
      final start = (x * perColumn).floor();
      final end = math.max(start + 1, ((x + 1) * perColumn).floor());
      var lo = 32767;
      var hi = -32768;
      for (var i = start; i < end && i < samples.length; i++) {
        final s = samples[i];
        if (s < lo) lo = s;
        if (s > hi) hi = s;
      }
      final top = (mid - hi * scale).clamp(0.0, size.height);
      final bottom = math.max((mid - lo * scale).clamp(0.0, size.height), top + 1);
      canvas.drawLine(Offset(x + 0.5, top), Offset(x + 0.5, bottom), wave);
    }
  }

  @override
  bool shouldRepaint(LiveWaveformPainter old) =>
      old.version != version || old.zoom != zoom || old.color != color;
}
