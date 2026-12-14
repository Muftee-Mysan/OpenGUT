import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opengut_app/bs_analysis.dart';

/// A 36-byte event as bs_pack_event() writes it.
Uint8List _event({int type = 1, int reject = 0, int harmonic = -128}) {
  final b = ByteData(36)
    ..setUint8(0, 1) // version
    ..setUint8(1, 7) // session
    ..setUint8(2, type)
    ..setUint8(3, reject)
    ..setUint32(4, 42, Endian.little)
    ..setUint32(8, 61250, Endian.little)
    ..setUint16(12, 180, Endian.little)
    ..setUint16(14, 0, Endian.little)
    ..setInt8(16, harmonic)
    ..setInt8(17, -23)
    ..setUint8(18, 12)
    ..setUint8(19, 3)
    ..setUint32(20, 62000, Endian.little);
  for (var t = 0; t < 6; t++) {
    b.setUint16(24 + 2 * t, t + 1, Endian.little);
  }
  return b.buffer.asUint8List();
}

void main() {
  test('parses a kept event', () {
    final e = BsEvent.parse(_event())!;
    expect(e.kept, isTrue);
    expect(e.typeCode, 'MB');
    expect(e.seq, 42);
    expect(e.startMs, 61250);
    expect(e.durationMs, 180);
    expect(e.harmonicDb, isNull);
    expect(e.peakDb, -23);
    expect(e.ambientPct, 12);
    expect(e.pulses, 3);
    expect(e.toCsv(), '42,61.250,180,MB,,3,,,-23,12');
  });

  test('parses a rejected event and a harmonic level', () {
    final e = BsEvent.parse(_event(type: 0xFF, reject: 2, harmonic: 9))!;
    expect(e.kept, isFalse);
    expect(e.typeCode, '-');
    expect(e.rejectName, 'click');
    expect(e.harmonicDb, 9);
  });

  test('ignores short or unknown messages', () {
    expect(BsEvent.parse(_event().sublist(0, 35)), isNull);
    expect(BsEvent.parse(_event()..[0] = 2), isNull);
  });

  test('parses the summary', () {
    final b = ByteData(32)
      ..setUint32(0, 192000, Endian.little)
      ..setUint32(4, 167, Endian.little)
      ..setUint32(20, 113000, Endian.little);
    const kept = [100, 20, 5, 3, 2, 10];
    for (var t = 0; t < 6; t++) {
      b.setUint16(8 + 2 * t, kept[t], Endian.little);
    }
    final s = BsSummary.parse(b.buffer.asUint8List())!;
    expect(s.analysedMs, 192000);
    expect(s.events, 167);
    expect(s.keptByType, kept);
    expect(s.kept, 140);
    expect(s.perMinute, closeTo(43.75, 1e-9));
    expect(s.tookMs, 113000);
    expect(BsSummary.parse(Uint8List(10)), isNull);
  });

  test('writes the CSV', () {
    final csv = bsEventsCsv('REC/rec0001.wav', [BsEvent.parse(_event())!]);
    final lines = csv.trim().split('\n');
    expect(lines[0], startsWith('# '));
    expect(lines[1], BsEvent.csvHeader);
    expect(lines, hasLength(3));
  });
}
