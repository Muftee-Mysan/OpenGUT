import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:permission_handler/permission_handler.dart';

import 'platform.dart';

const bool isBrowser = false;

/// Where downloads go. Android: the shared Download folder, so other apps
/// (file managers, Drive, a PC over USB) can see the files.
Directory get _folder => Platform.isAndroid
    ? Directory('/storage/emulated/0/Download/OpenGUT')
    : Directory('${Directory.systemTemp.path}/OpenGUT');

String get downloadsLabel => _folder.path;

/// Interrupted downloads resume from their .part file.
const bool resumesDownloads = true;

/// Creates the downloads folder; Android 9/10 need the storage permission.
Future<void> prepareDownloads() async {
  final dir = _folder;
  try {
    await dir.create(recursive: true);
    return;
  } catch (_) {
    if (await Permission.storage.request().isGranted) {
      try {
        await dir.create(recursive: true);
        return;
      } catch (_) {}
    }
  }
  throw FileSystemException('Cannot write to ${dir.path}.');
}

/// Files already downloaded: name -> size.
Map<String, int> savedDownloads() {
  final dir = _folder;
  if (!dir.existsSync()) return {};
  return {
    for (final f in dir.listSync().whereType<File>()) f.uri.pathSegments.last: f.lengthSync(),
  };
}

class _FileTarget implements DownloadTarget {
  final File finished;
  final File part;
  final RandomAccessFile out;
  @override
  final int offset;

  _FileTarget(this.finished, this.part, this.out, this.offset);

  @override
  void add(Uint8List data) => out.writeFromSync(data);

  @override
  Future<void> finish() async {
    await out.close();
    if (finished.existsSync()) await finished.delete();
    await part.rename(finished.path);
  }

  @override
  Future<void> close() => out.close();
}

/// Opens [name] for download, resuming name.part if it is there and not
/// longer than [size].
Future<DownloadTarget> openDownload(String name, int size) async {
  final finished = File('${_folder.path}/$name');
  final part = File('${finished.path}.part');
  var offset = part.existsSync() ? part.lengthSync() : 0;
  if (offset > size) offset = 0;
  final out = await part.open(mode: offset > 0 ? FileMode.append : FileMode.write);
  return _FileTarget(finished, part, out, offset);
}

/// Saves a small file (CSV) next to the downloads; returns where it went.
Future<String> saveFile(String name, List<int> bytes) async {
  await prepareDownloads();
  final f = File('${_folder.path}/$name');
  await f.writeAsBytes(bytes);
  return f.path;
}

const _decoder = MethodChannel('org.opengut/audio_decoder');

/// Decodes MP3/AAC/WAV/FLAC/OGG with Android's MediaCodec (AudioDecoder.kt).
Future<DecodedAudio> decodeAudio(PlatformFile file, int sampleRate) async {
  final result = await _decoder.invokeMapMethod<String, Object?>('decode', {
    'path': file.path ?? file.uri.toString(),
    'sampleRate': sampleRate,
  });
  if (result == null) throw StateError('Decoder returned nothing');
  return DecodedAudio(
    result['pcm'] as Uint8List,
    result['sourceRate'] as int,
    result['sourceChannels'] as int,
  );
}
