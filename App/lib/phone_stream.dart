import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';

import 'adpcm.dart';
import 'opengut_ble.dart';
import 'platform/platform.dart' as platform;

/// A phone audio file decoded to the board's stream format (8 kHz stereo 16-bit).
class PhoneAudio {
  final String name;
  final Int16List stereo; // L, R, L, R, ...
  final int sourceRate;
  final int sourceChannels;

  PhoneAudio(this.name, this.stereo, this.sourceRate, this.sourceChannels);

  int get frames => stereo.length ~/ 2;

  Duration get duration => Duration(milliseconds: frames * 1000 ~/ kPhoneStreamSampleRate);

  /// Decodes MP3/AAC/WAV/FLAC/OGG: Android's MediaCodec (AudioDecoder.kt) on
  /// the phone, Web Audio in the browser.
  static Future<PhoneAudio> decode(PlatformFile file) async {
    final decoded = await platform.decodeAudio(file, kPhoneStreamSampleRate);

    // Copy into a fresh buffer: an Int16 view needs 2-byte alignment.
    final pcm = Uint8List.fromList(decoded.pcm);
    return PhoneAudio(
      file.name,
      pcm.buffer.asInt16List(0, pcm.lengthInBytes ~/ 2),
      decoded.sourceRate,
      decoded.sourceChannels,
    );
  }
}

/// Streams [audio] to the board's DAC, sending one packet per credit the board grants,
/// so the board's DAC sets the pace and its buffer never overflows.
class PhoneStreamer {
  /// If no credits arrive for this long the board has stopped (e.g. Button 2).
  static const _creditTimeout = Duration(seconds: 3);

  final OpenGutConnection connection;
  final PhoneAudio audio;
  final void Function(double sentFraction, int underruns) onProgress;

  bool _stopped = false;
  int _credits = 0;
  int underruns = 0;
  Completer<void>? _creditArrived;

  PhoneStreamer(this.connection, this.audio, {required this.onProgress});

  /// Returns when everything is sent (the board then plays out its ~0.5 s buffer).
  Future<void> run() async {
    final sub = connection.phoneCredits.listen((c) {
      _credits += c.credits;
      underruns = c.underruns;
      _creditArrived?.complete();
      _creditArrived = null;
    });

    try {
      final grant = await connection.startPhoneStream();
      _credits += grant.credits;
      final framesPerPacket = grant.framesPerPacket;
      final encoder = PhoneStreamEncoder();
      var frame = 0;

      while (frame < audio.frames && !_stopped) {
        if (_credits == 0) {
          final waiter = _creditArrived = Completer<void>();
          try {
            await waiter.future.timeout(_creditTimeout);
          } on TimeoutException {
            return; // the board stopped playing
          }
          continue;
        }

        final frames = math.min(framesPerPacket, audio.frames - frame);
        await connection.sendPhonePacket(encoder.packet(audio.stereo, frame, frames));
        _credits--;
        frame += frames;
        onProgress(frame / audio.frames, underruns);
      }

      if (!_stopped) {
        await connection.endPhoneStream();
      }
    } finally {
      await sub.cancel();
    }
  }

  Future<void> stop() async {
    _stopped = true;
    _creditArrived?.complete();
    await connection.stopMode();
  }
}
