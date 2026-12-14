import 'dart:typed_data';

import 'package:flutter/material.dart';

/// Bowel-sound analysis results from the board (Firmware/src/bs_classify.c,
/// signal features only, no ML). Event model, names and colours from Lithira
/// Budvin's bs_events.dart (App-Study).

/// Bowel-sound types of Du et al. (Sensors 2018), in the firmware's order.
const List<String> kBsTypes = ['SB', 'MB', 'CRS', 'HS', 'CS', 'UNC'];

const Map<String, String> kBsTypeNames = {
  'SB': 'Single burst',
  'MB': 'Multiple bursts',
  'CRS': 'Continuous random sound',
  'HS': 'Harmonic sound',
  'CS': 'Combination',
  'UNC': 'Unclassified',
};

/// Share of each type in the paper (10 fasting participants).
const Map<String, double> kBsPaperPct = {'SB': 87.8, 'MB': 7.8, 'CRS': 3.5, 'HS': 0.9};

const List<Color> kBsColors = [
  Color(0xFF42A5F5), // SB  blue
  Color(0xFFFFA726), // MB  orange
  Color(0xFF66BB6A), // CRS green
  Color(0xFFEF5350), // HS  red
  Color(0xFFAB47BC), // CS  purple
  Color(0xFF9E9E9E), // UNC grey
];

const List<String> _rejectNames = ['', 'outside sound', 'click', 'too long'];

/// One event (36-byte message, bs_pack_event() in bs_classify.h).
class BsEvent {
  final int type; // 0..5, 0xFF = rejected
  final int reject; // 0 kept, 1 ambient, 2 click, 3 too long
  final int seq;
  final int startMs; // from the start of the file
  final int durationMs;
  final int f0Hz; // 0 = none
  final int? harmonicDb;
  final int peakDb;
  final int ambientPct;
  final int pulses;

  const BsEvent(this.type, this.reject, this.seq, this.startMs, this.durationMs, this.f0Hz,
      this.harmonicDb, this.peakDb, this.ambientPct, this.pulses);

  /// Null if it isn't a version 1 message.
  static BsEvent? parse(List<int> data) {
    if (data.length < 36 || data[0] != 1) return null;
    final b = data is Uint8List ? data : Uint8List.fromList(data);
    final v = ByteData.sublistView(b);
    final h = v.getInt8(16);
    return BsEvent(
      b[2],
      b[3],
      v.getUint32(4, Endian.little),
      v.getUint32(8, Endian.little),
      v.getUint16(12, Endian.little),
      v.getUint16(14, Endian.little),
      h == -128 ? null : h,
      v.getInt8(17),
      b[18],
      b[19],
    );
  }

  bool get kept => reject == 0 && type < kBsTypes.length;
  String get typeCode => kept ? kBsTypes[type] : '-';
  String get rejectName => reject < _rejectNames.length ? _rejectNames[reject] : 'rejected';
  Color get color => kept ? kBsColors[type] : const Color(0xFF757575);

  static const csvHeader = 'seq,start_s,duration_ms,type,rejected,pulses,f0_hz,harmonic_db,peak_db,ambient_pct';

  String toCsv() => [
        seq,
        (startMs / 1000).toStringAsFixed(3),
        durationMs,
        typeCode,
        rejectName,
        pulses,
        f0Hz == 0 ? '' : f0Hz,
        harmonicDb ?? '',
        peakDb,
        ambientPct,
      ].join(',');
}

/// Final reply of an analysis.
class BsSummary {
  final int analysedMs;
  final int events; // kept and rejected
  final List<int> keptByType; // SB..UNC
  final int tookMs;

  const BsSummary(this.analysedMs, this.events, this.keptByType, this.tookMs);

  static BsSummary? parse(Uint8List p) {
    if (p.length < 20) return null;
    final v = ByteData.sublistView(p);
    return BsSummary(
      v.getUint32(0, Endian.little),
      v.getUint32(4, Endian.little),
      [for (var t = 0; t < 6; t++) v.getUint16(8 + 2 * t, Endian.little)],
      p.length >= 24 ? v.getUint32(20, Endian.little) : 0,
    );
  }

  int get kept => keptByType.fold(0, (a, b) => a + b);

  /// Kept events per minute of audio.
  double get perMinute => analysedMs > 0 ? kept * 60000 / analysedMs : 0;
}

/// The events file written next to the downloads.
String bsEventsCsv(String recording, List<BsEvent> events) => [
      '# OpenGUT bowel-sound events (board classifier, signal features), $recording',
      BsEvent.csvHeader,
      for (final e in events) e.toCsv(),
      '',
    ].join('\n');
