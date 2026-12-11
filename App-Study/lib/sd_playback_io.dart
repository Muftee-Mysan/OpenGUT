import 'dart:io';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:path_provider/path_provider.dart';

/// Writes the WAV to the app's temporary folder (cleared by the system,
/// not a saved recording) and returns it as a player source.
Future<Source> wavSource(Uint8List bytes, String fileName) async {
  final dir = await getTemporaryDirectory();
  final file = File('${dir.path}/sd_$fileName');
  await file.writeAsBytes(bytes, flush: true);
  return DeviceFileSource(file.path, mimeType: 'audio/wav');
}
