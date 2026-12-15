import 'dart:js_interop';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:web/web.dart' as web;

import 'platform.dart';

const bool isBrowser = true;

String get downloadsLabel => "your browser's Downloads folder";

/// A web page cannot append to a file, so a download is kept in memory and
/// saved when it is complete; an interrupted one starts again.
const bool resumesDownloads = false;

Future<void> prepareDownloads() async {}

/// Recordings downloaded from this tab (the page cannot look into the
/// Downloads folder): name -> size.
final Map<String, int> _saved = {};

Map<String, int> savedDownloads() => Map.of(_saved);

/// Hands [bytes] to the browser as a download named [name].
void _download(String name, List<Uint8List> parts, String mime) {
  final blob = web.Blob(
    <JSAny>[for (final p in parts) p.toJS].toJS,
    web.BlobPropertyBag(type: mime),
  );
  final url = web.URL.createObjectURL(blob);
  final link = web.HTMLAnchorElement()
    ..href = url
    ..download = name;
  web.document.body!.append(link);
  link.click();
  link.remove();
  // Give the browser a moment to start the download before freeing the data.
  Future<void>.delayed(const Duration(seconds: 10), () => web.URL.revokeObjectURL(url));
}

String _mimeFor(String name) {
  final n = name.toLowerCase();
  if (n.endsWith('.wav')) return 'audio/wav';
  if (n.endsWith('.csv')) return 'text/csv';
  if (n.endsWith('.json')) return 'application/json';
  return 'application/octet-stream';
}

class _MemoryTarget implements DownloadTarget {
  final String name;
  // Blocks of up to 1 MB: one Blob part each, so no single huge copy.
  final List<Uint8List> _blocks = [];
  final BytesBuilder _buf = BytesBuilder(copy: false);
  int _size = 0;

  _MemoryTarget(this.name);

  @override
  int get offset => 0;

  @override
  void add(Uint8List data) {
    _buf.add(Uint8List.fromList(data));
    _size += data.length;
    if (_buf.length >= 1 << 20) _blocks.add(_buf.takeBytes());
  }

  @override
  Future<void> finish() async {
    if (_buf.isNotEmpty) _blocks.add(_buf.takeBytes());
    _download(name, _blocks, _mimeFor(name));
    _saved[name] = _size;
    _blocks.clear();
  }

  @override
  Future<void> close() async {
    _blocks.clear();
    _buf.clear();
  }
}

Future<DownloadTarget> openDownload(String name, int size) async => _MemoryTarget(name);

/// Saves a small file (CSV) as a browser download.
Future<String> saveFile(String name, List<int> bytes) async {
  _download(name, [Uint8List.fromList(bytes)], _mimeFor(name));
  return '$downloadsLabel ($name)';
}

/// Decodes with the browser's Web Audio (MP3, AAC, WAV, FLAC, OGG in Chrome)
/// and resamples to [sampleRate] stereo; mono is copied to both channels.
Future<DecodedAudio> decodeAudio(PlatformFile file, int sampleRate) async {
  final bytes = await file.readAsBytes();
  final context = web.AudioContext();
  try {
    // decodeAudioData takes over the buffer, so give it a copy.
    final source = await context.decodeAudioData(Uint8List.fromList(bytes).buffer.toJS).toDart;
    final frames = (source.duration * sampleRate).ceil();
    if (frames <= 0) throw const FormatException('The file has no audio.');

    final offline = web.OfflineAudioContext(
      web.OfflineAudioContextOptions(numberOfChannels: 2, length: frames, sampleRate: sampleRate),
    );
    final node = offline.createBufferSource()..buffer = source;
    node.connect(offline.destination);
    node.start();
    final rendered = await offline.startRendering().toDart;

    final left = rendered.getChannelData(0).toDart;
    final right = rendered.getChannelData(1).toDart;
    final pcm = Int16List(frames * 2);
    for (var i = 0; i < frames; i++) {
      pcm[2 * i] = (left[i].clamp(-1.0, 1.0) * 32767).round();
      pcm[2 * i + 1] = (right[i].clamp(-1.0, 1.0) * 32767).round();
    }
    return DecodedAudio(pcm.buffer.asUint8List(), source.sampleRate.round(), source.numberOfChannels);
  } finally {
    await context.close().toDart;
  }
}
