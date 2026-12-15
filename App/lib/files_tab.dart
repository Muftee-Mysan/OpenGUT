import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'analysis_page.dart';
import 'opengut_ble.dart';
import 'platform/platform.dart' as platform;

/// Downloads recordings (WAV + _imu.csv) from the board's SD card into
/// Download/OpenGUT on the phone (the Downloads folder in a browser), and
/// starts the board's bowel-sound analysis of a recording. Firmware 2.0.0+
/// (opcodes 0x22-0x25).
///
/// On the phone an interrupted download stays as name.part and resumes from
/// there; in a browser it starts again.
class FilesTab extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final void Function(Object error) onError;

  const FilesTab({super.key, required this.connection, required this.status, required this.onError});

  /// The `_imu.csv` the firmware writes next to a recording.
  static String imuFileFor(String wavName) {
    final dot = wavName.toLowerCase().endsWith('.wav') ? wavName.length - 4 : wavName.length;
    return '${wavName.substring(0, dot)}_imu.csv';
  }

  @override
  State<FilesTab> createState() => _FilesTabState();
}

class _Transfer {
  final String name;
  final int total;
  int done;
  final int startedAt;
  final Stopwatch clock = Stopwatch()..start();

  _Transfer(this.name, this.total, this.done) : startedAt = done;

  double get fraction => total > 0 ? done / total : 0;
  double get kBps {
    final s = clock.elapsedMilliseconds / 1000;
    return s > 0.5 ? (done - startedAt) / 1024 / s : 0;
  }
}

class _FilesTabState extends State<FilesTab> {
  List<SdFile>? _files;
  bool _loading = false;
  bool _cancelling = false;
  _Transfer? _transfer;
  final Map<String, int> _local = {}; // downloaded files: name -> size

  @override
  void initState() {
    super.initState();
    if (widget.connection.firmwareVersion != null) _refresh();
  }

  bool get _supported => widget.connection.firmwareVersion != null; // 2.0.0+
  bool get _busy => widget.status?.modeRunning ?? false;
  bool get _downloading => _transfer != null;

  void _scanLocal() {
    _local
      ..clear()
      ..addAll(platform.savedDownloads());
  }

  bool _isDownloaded(SdFile f) => _local[f.name.split('/').last] == f.size;

  Future<void> _refresh() async {
    if (_loading || _downloading) return;
    setState(() => _loading = true);
    try {
      final files = await widget.connection.listFiles();
      _scanLocal();
      if (mounted) setState(() => _files = files);
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<bool> _ensureFolder() async {
    try {
      await platform.prepareDownloads();
      return true;
    } catch (e) {
      widget.onError(e);
      return false;
    }
  }

  /// Downloads [names] in order; recordings bring their _imu.csv along.
  Future<void> _download(List<SdFile> files) async {
    if (_downloading || files.isEmpty || !await _ensureFolder()) return;
    if (widget.status?.streaming ?? false) {
      // The live stream shares the radio and would halve the speed.
      try {
        await widget.connection.stopStream();
      } catch (_) {}
    }

    _cancelling = false;
    var count = 0;
    try {
      for (final f in files) {
        if (_cancelling) break;
        await _downloadOne(f.name, f.size);
        count++;
        if (f.isRecording && !_cancelling) {
          final imu = FilesTab.imuFileFor(f.name);
          final size = await widget.connection.fileSize(imu);
          if (size != null) await _downloadOne(imu, size);
        }
      }
      if (mounted && count > 0 && !_cancelling) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text('Saved $count recording${count == 1 ? '' : 's'} to ${platform.downloadsLabel}')));
      }
    } catch (e) {
      if (!(e is OpenGutException && e.code == -4)) widget.onError(e);
    } finally {
      _scanLocal();
      if (mounted) setState(() => _transfer = null);
    }
  }

  Future<void> _downloadOne(String name, int size) async {
    final fileName = name.split('/').last;
    if (_local[fileName] == size) return;

    final out = await platform.openDownload(fileName, size);
    final transfer = _Transfer(name, size, out.offset);
    setState(() => _transfer = transfer);
    var lastPaint = 0;
    var complete = false;
    try {
      if (out.offset < size) {
        await widget.connection.readFile(name, out.offset, (Uint8List data) {
          out.add(data);
          transfer.done += data.length;
          final now = transfer.clock.elapsedMilliseconds;
          if (now - lastPaint > 200 && mounted) {
            lastPaint = now;
            setState(() {});
          }
        });
      }
      complete = true;
    } finally {
      if (complete) {
        await out.finish();
        _local[fileName] = size;
      } else {
        await out.close();
      }
    }
  }

  /// The board analyses the recording on its card; nothing is downloaded.
  Future<void> _analyse(SdFile f) async {
    if (widget.status?.streaming ?? false) {
      try {
        await widget.connection.stopStream();
      } catch (_) {}
    }
    if (!mounted) return;
    await Navigator.of(context).push(MaterialPageRoute<void>(
        builder: (_) => AnalysisPage(connection: widget.connection, file: f)));
    _scanLocal();
    if (mounted) setState(() {});
  }

  Future<void> _cancel() async {
    _cancelling = true;
    try {
      await widget.connection.cancelFile();
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (!_supported) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text(
            'Downloading recordings needs board firmware 2.0.0 or later.\n'
            'Update the firmware with the button in the top bar.',
            textAlign: TextAlign.center,
          ),
        ),
      );
    }

    final files = _files ?? const <SdFile>[];
    final recordings = files.where((f) => f.isRecording).toList();
    final fresh = recordings.where((f) => !_isDownloaded(f)).toList();
    final transfer = _transfer;

    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Row(
            children: [
              Expanded(
                child: FilledButton.icon(
                  onPressed: (_busy || _downloading || fresh.isEmpty) ? null : () => _download(fresh),
                  icon: const Icon(Icons.download),
                  label: Text(fresh.isEmpty ? 'All recordings downloaded' : 'Download new (${fresh.length})'),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.outlined(
                tooltip: 'Refresh',
                onPressed: (_loading || _downloading) ? null : _refresh,
                icon: _loading
                    ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.refresh),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
              'Saved to ${platform.downloadsLabel}, with each recording\'s _imu.csv.'
              '${platform.resumesDownloads ? '' : ' Keep this tab open until a download finishes.'}',
              style: theme.textTheme.bodySmall),
          if (_busy)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Card(
                color: theme.colorScheme.tertiaryContainer,
                child: const ListTile(
                  leading: Icon(Icons.info_outline),
                  title: Text('The board is busy'),
                  subtitle: Text('Stop the recording, playback or loopback to download. '
                      'A recording started during a download stops it'
                      '${platform.resumesDownloads ? '; it resumes later.' : '.'}'),
                ),
              ),
            ),
          if (transfer != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(transfer.name.split('/').last, style: theme.textTheme.titleSmall),
                      const SizedBox(height: 8),
                      LinearProgressIndicator(value: transfer.fraction),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '${(transfer.done / 1e6).toStringAsFixed(1)} / ${(transfer.total / 1e6).toStringAsFixed(1)} MB'
                              '  ·  ${transfer.kBps.toStringAsFixed(0)} kB/s',
                              style: theme.textTheme.bodySmall,
                            ),
                          ),
                          TextButton(onPressed: _cancelling ? null : _cancel, child: const Text('Cancel')),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ),
          const SizedBox(height: 12),
          if (_files != null && recordings.isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 24),
              child: Text('No recordings on the card yet.', textAlign: TextAlign.center),
            ),
          for (final f in recordings)
            Card(
              child: ListTile(
                leading: Icon(_isDownloaded(f) ? Icons.check_circle : Icons.audio_file,
                    color: _isDownloaded(f) ? theme.colorScheme.primary : null),
                title: Text(f.displayName),
                subtitle: Text(f.sizeLabel),
                trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                  IconButton(
                    tooltip: 'Analyse bowel sounds',
                    icon: const Icon(Icons.graphic_eq),
                    onPressed: (_busy || _downloading) ? null : () => _analyse(f),
                  ),
                  IconButton(
                    tooltip: 'Download',
                    icon: const Icon(Icons.download),
                    onPressed: (_busy || _downloading) ? null : () => _download([f]),
                  ),
                ]),
              ),
            ),
        ],
      ),
    );
  }
}
