import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';

/// In the browser the player takes the bytes directly.
Future<Source> wavSource(Uint8List bytes, String fileName) async =>
    BytesSource(bytes, mimeType: 'audio/wav');
