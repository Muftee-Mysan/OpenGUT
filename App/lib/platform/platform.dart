/// What differs between the Android app and the browser version (the same
/// code built with `flutter build web`, served from open-gut.web.app):
/// where files go, how audio is decoded, and Bluetooth set-up.
///
/// Android: platform_io.dart. Browser: platform_web.dart.
library;

import 'dart:typed_data';

export 'platform_io.dart' if (dart.library.js_interop) 'platform_web.dart';

/// A file being downloaded from the board.
abstract class DownloadTarget {
  /// Bytes already saved by an earlier, interrupted download (resume point).
  int get offset;

  void add(Uint8List data);

  /// Keeps the finished file (Android: renames name.part; browser: saves it
  /// to the Downloads folder).
  Future<void> finish();

  /// Closes without finishing; on Android the .part file stays for a resume.
  Future<void> close();
}

/// Audio decoded to 16-bit PCM at the requested rate.
class DecodedAudio {
  final Uint8List pcm; // interleaved stereo, little-endian 16-bit
  final int sourceRate;
  final int sourceChannels;

  const DecodedAudio(this.pcm, this.sourceRate, this.sourceChannels);
}
