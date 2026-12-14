import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'dart:io';
import 'dart:math' as math;

import 'package:opengut_app/adpcm.dart';
import 'package:opengut_app/audio_buffer.dart';
import 'package:opengut_app/imu.dart';
import 'package:opengut_app/opengut_ble.dart';

/// Builds an Audio notification exactly as the firmware does.
List<int> audioPacket(int firstFrame, List<int> interleaved) {
  final data = ByteData(4 + interleaved.length * 2);
  data.setUint32(0, firstFrame, Endian.little);
  for (var i = 0; i < interleaved.length; i++) {
    data.setInt16(4 + i * 2, interleaved[i], Endian.little);
  }
  return data.buffer.asUint8List();
}

void main() {
  test('decodes the status bytes read from the PCB in nRF Connect', () {
    // 01-01-00-02-A0-0F-80-3E-62-15-00-00-00-00-00-00
    final status = OpenGutStatus.parse(
        [0x01, 0x01, 0x00, 0x02, 0xA0, 0x0F, 0x80, 0x3E, 0x62, 0x15, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])!;

    expect(status.version, 1);
    expect(status.streaming, isTrue);
    expect(status.recording, isFalse);
    expect(status.modeName, 'Record');
    expect(status.channels, 2);
    expect(status.streamRate, 4000);
    expect(status.captureRate, 16000);
    expect(status.sentPackets, 5474);
    expect(status.droppedPackets, 0);
  });

  test('decodes a protocol v2 status with playback fields', () {
    final name = 'gut1.wav'.codeUnits;
    final bytes = ByteData(24 + name.length)
      ..setUint8(0, 2)
      ..setUint8(1, 0x08) // mode running
      ..setUint8(2, 2) // playback
      ..setUint8(3, 2)
      ..setUint16(4, 4000, Endian.little)
      ..setUint16(6, 16000, Endian.little)
      ..setUint32(16, 65000, Endian.little)
      ..setInt8(20, -2)
      ..setUint16(21, 250, Endian.little)
      ..setUint8(23, name.length);
    final value = [...bytes.buffer.asUint8List(0, 24), ...name];

    final status = OpenGutStatus.parse(value)!;

    expect(status.modeRunning, isTrue);
    expect(status.mode, BoardMode.playback);
    expect(status.modeElapsedMs, 65000);
    expect(status.lastResult, -2);
    expect(status.playbackProgress, closeTo(0.25, 1e-9));
    expect(status.playbackFile, 'gut1.wav');
  });

  test('parses command replies, including negative errno results', () {
    final entry = OpenGutResponse.parse([0x20, 7, 1, 0, 0, 0x10, 0, 0, 0, ...'a.wav'.codeUnits])!;
    final error = OpenGutResponse.parse([0x21, 8, 0xF0])!; // -16 = EBUSY

    expect(entry.opcode, 0x20);
    expect(entry.requestId, 7);
    expect(entry.result, OpenGutResponse.resultEntry);
    expect(entry.payload.length, 11);
    expect(error.result, -16);
    expect(OpenGutException(error.result).toString(), contains('busy'));
  });

  test('parses an audio packet into interleaved L/R samples', () {
    final packet = AudioPacket.parse(audioPacket(120, [1, -1, 32767, -32768]))!;

    expect(packet.firstFrame, 120);
    expect(packet.frameCount, 2);
    expect(packet.interleaved, [1, -1, 32767, -32768]);
  });

  test('fills dropped packets with silence and counts them', () {
    final buffer = StereoRingBuffer(seconds: 1);

    buffer.addPacket(AudioPacket.parse(audioPacket(0, [10, 20, 11, 21]))!); // frames 0-1
    buffer.addPacket(AudioPacket.parse(audioPacket(5, [12, 22]))!); // frames 2-4 lost

    expect(buffer.receivedFrames, 3);
    expect(buffer.lostFrames, 3);
    expect(buffer.length, 6);

    final newest = buffer.capacity - 1;
    expect(buffer.sampleAt(buffer.left, newest), 12);
    expect(buffer.sampleAt(buffer.right, newest), 22);
    expect(buffer.sampleAt(buffer.left, newest - 1), 0); // silence for the gap
    expect(buffer.sampleAt(buffer.left, newest - 4), 11);
    expect(buffer.sampleAt(buffer.left, newest - 5), 10);
  });

  test('a restarted stream (counter back to 0) is not counted as loss', () {
    final buffer = StereoRingBuffer(seconds: 1);

    buffer.addPacket(AudioPacket.parse(audioPacket(600, [1, 1]))!);
    buffer.addPacket(AudioPacket.parse(audioPacket(0, [2, 2]))!);

    expect(buffer.lostFrames, 0);
    expect(buffer.receivedFrames, 2);
  });

  test('keeps only the newest second once full', () {
    final buffer = StereoRingBuffer(seconds: 1);
    final frames = List<int>.generate(2 * kStreamSampleRate + 200, (i) => i % 1000);

    buffer.addPacket(AudioPacket.parse(audioPacket(0, frames))!);

    expect(buffer.length, buffer.capacity);
    expect(buffer.sampleAt(buffer.left, buffer.capacity - 1), frames[frames.length - 2]);
  });

  test('phone-stream packets carry the decoder state and one byte per frame', () {
    final stereo = Int16List.fromList([for (var i = 0; i < 20; i++) i * 100]);
    final encoder = PhoneStreamEncoder();

    final first = encoder.packet(stereo, 0, 6);
    final second = encoder.packet(stereo, 6, 4);

    expect(first.length, 8 + 6);
    expect(ByteData.sublistView(first).getUint16(0, Endian.little), 0);
    expect(ByteData.sublistView(second).getUint16(0, Endian.little), 1);
    expect(first[4], 0); // left step index starts at 0
  });

  test('ADPCM round trip of 200/330 Hz tones stays within 3 % of full scale', () {
    const frames = 8000;
    final stereo = Int16List(frames * 2);
    for (var i = 0; i < frames; i++) {
      stereo[2 * i] = (12000 * math.sin(2 * math.pi * 200 * i / 8000)).round();
      stereo[2 * i + 1] = (8000 * math.sin(2 * math.pi * 330 * i / 8000)).round();
    }

    final encoder = PhoneStreamEncoder();
    final decoderL = ImaAdpcm();
    final decoderR = ImaAdpcm();
    final packets = BytesBuilder();
    var maxError = 0;
    for (var f = 0; f < frames; f += 236) {
      final n = math.min(236, frames - f);
      final packet = encoder.packet(stereo, f, n);
      packets.add([packet.length & 0xFF, packet.length >> 8, ...packet]);
      final header = ByteData.sublistView(packet);
      decoderL
        ..predictor = header.getInt16(2, Endian.little)
        ..index = packet[4];
      decoderR
        ..predictor = header.getInt16(5, Endian.little)
        ..index = packet[7];
      for (var i = 0; i < n; i++) {
        final byte = packet[8 + i];
        final errorL = (decoderL.decode(byte & 0x0F) - stereo[2 * (f + i)]).abs();
        final errorR = (decoderR.decode(byte >> 4) - stereo[2 * (f + i) + 1]).abs();
        if (f > 0) maxError = math.max(maxError, math.max(errorL, errorR));
      }
    }

    // The first packet is skipped above: the step size adapts up from its smallest value.
    expect(maxError, lessThan(32768 ~/ 100 * 3));

    // Export the packets so they can be checked against the firmware's C decoder.
    Directory('build').createSync(recursive: true);
    File('build/adpcm_packets.bin').writeAsBytesSync(packets.toBytes());
    File('build/adpcm_source.bin').writeAsBytesSync(stereo.buffer.asUint8List());
  });

  test('recordings in REC/ are recognised and shown without the folder', () {
    const recording = SdFile('REC/rec0042_2026-10-12_14-30-05.wav', 1024);
    const stimulus = SdFile('gut1.wav', 2048);

    expect(recording.isRecording, isTrue);
    expect(recording.displayName, 'rec0042_2026-10-12_14-30-05.wav');
    expect(stimulus.isRecording, isFalse);
    expect(stimulus.displayName, 'gut1.wav');
  });

  test('decodes the protocol v3 IMU flags in the main status', () {
    final bytes = List<int>.filled(24, 0)
      ..[0] = 3
      ..[1] = 0x6A; // recording, mode running, IMU present, IMU logging
    final status = OpenGutStatus.parse(bytes)!;

    expect(status.recording, isTrue);
    expect(status.imuPresent, isTrue);
    expect(status.imuLogging, isTrue);
    expect(status.streaming, isFalse);
  });

  /// Builds an IMU Data notification exactly as Firmware/src/ble_imu.c does.
  List<int> imuPacket(int seq, List<List<int>> records) {
    final data = ByteData(2 + records.length * 11)
      ..setUint8(0, seq)
      ..setUint8(1, records.length);
    for (var i = 0; i < records.length; i++) {
      final r = records[i];
      data
        ..setUint8(2 + i * 11, r[0])
        ..setUint32(3 + i * 11, r[1], Endian.little)
        ..setInt16(7 + i * 11, r[2], Endian.little)
        ..setInt16(9 + i * 11, r[3], Endian.little)
        ..setInt16(11 + i * 11, r[4], Endian.little);
    }
    return data.buffer.asUint8List();
  }

  test('parses IMU data packets and ignores the empty first notification', () {
    expect(ImuPacket.parse([]), isNull);

    final packet = ImuPacket.parse(imuPacket(5, [
      [ImuKind.accel, 0xFFFFFFF0, 100, -200, 8192],
      [ImuKind.gyro, 640, -1, 0, 32767],
    ]))!;

    expect(packet.seq, 5);
    expect(packet.records.length, 2);
    expect(packet.records[0].ticks, 0xFFFFFFF0);
    expect(packet.records[0].z, 8192);
    expect(packet.records[1].x, -1);

    // A count larger than the payload is clamped.
    final short = imuPacket(1, [
      [0, 1, 2, 3, 4]
    ])
      ..[1] = 9;
    expect(ImuPacket.parse(short)!.records.length, 1);
  });

  test('decodes an 80-byte v3 IMU status', () {
    final d = ByteData(80)
      ..setUint8(0, 3)
      ..setUint8(1, 2) // streaming
      ..setUint8(2, 12)
      ..setUint16(8, 2380, Endian.little)
      ..setUint16(10, 4, Endian.little)
      ..setUint16(12, 250, Endian.little)
      ..setFloat32(14, 100.3, Endian.little)
      ..setFloat32(18, 100.3, Endian.little)
      ..setUint32(22, 1234, Endian.little)
      ..setFloat32(30, 50.1, Endian.little)
      ..setUint8(38, 3)
      ..setUint8(39, 2)
      ..setUint8(42, 0)
      ..setUint8(43, 0)
      ..setUint8(44, 0x1F)
      ..setUint8(70, 3) // record + live
      ..setUint8(71, 1)
      ..setUint32(72, 6043, Endian.little)
      ..setUint32(76, 0, Endian.little);
    final s = ImuStatus.parse(d.buffer.asUint8List())!;

    expect(s.state, ImuState.streaming);
    expect(s.kernelVersion, 2380);
    expect(s.accelRangeG, 4);
    expect(s.gyroRangeDps, 250);
    expect(s.accelRateHz, closeTo(100.3, 1e-3));
    expect(s.accuracyAccel, 3);
    expect(s.selfTestPassed, isTrue);
    expect(s.calibrationText, contains('axes remapped'));
    expect(s.recordingUser, isTrue);
    expect(s.liveUser, isTrue);
    expect(s.logOpen, isTrue);
    expect(s.logRecords, 6043);

    // v1 status (30 bytes) still parses.
    expect(ImuStatus.parse(List<int>.filled(30, 0))!.state, ImuState.booting);
  });

  test('IMU buffer counts lost packets and keeps time across the tick wrap', () {
    final buffer = ImuBuffer();
    buffer.addPacket(ImuPacket.parse(imuPacket(0, [
      [ImuKind.accel, 0xFFFFFC00, 0, 0, 8192],
    ]))!);
    buffer.addPacket(ImuPacket.parse(imuPacket(1, [
      [ImuKind.accel, 0x00000200, 0, 0, 8192],
      [ImuKind.noMotion, 0x200, 0, 0, 0],
    ]))!);
    buffer.addPacket(ImuPacket.parse(imuPacket(4, [
      [ImuKind.accel, 0x00000600, 64, 0, 8192],
    ]))!);

    expect(buffer.lostPackets, 2);
    expect(buffer.accel.length, 3);
    expect(buffer.accel.age(0), 0x600 + 0x400); // wrapped u32 ticks
    expect(buffer.lastMotion, 'still');
    expect(buffer.accel.mean(10)![0], closeTo(64 / 3, 1e-9));
  });
}
