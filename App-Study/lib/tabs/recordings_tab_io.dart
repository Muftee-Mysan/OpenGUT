import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:share_plus/share_plus.dart';

import '../phone_recorder_io.dart';
import '../theme.dart';

/// Recordings tab: WAV files saved on this phone, newest first, with Share
/// and Delete. Sharing sends the WAV and its JSON summary together.
///
/// The list reloads when the tab is opened, when a new recording is saved
/// ([savedFiles]) and on pull-to-refresh.
class RecordingsTab extends StatefulWidget {
  final Stream<String>? savedFiles;
  final bool active;

  const RecordingsTab({super.key, this.savedFiles, this.active = true});

  @override
  State<RecordingsTab> createState() => _RecordingsTabState();
}

class _RecordingsTabState extends State<RecordingsTab> {
  late Future<List<SavedRecording>> _future;
  StreamSubscription<String>? _savedSub;
  String _folder = '';

  @override
  void initState() {
    super.initState();
    _future = SavedRecording.list();
    _savedSub = widget.savedFiles?.listen((_) => _reload());
    PhoneRecorder.recordingsDirectory().then((d) {
      if (mounted) setState(() => _folder = d.path);
    });
  }

  @override
  void didUpdateWidget(RecordingsTab old) {
    super.didUpdateWidget(old);
    if (widget.active && !old.active) _reload(); // tab opened
    if (widget.savedFiles != old.savedFiles) {
      _savedSub?.cancel();
      _savedSub = widget.savedFiles?.listen((_) => _reload());
    }
  }

  @override
  void dispose() {
    _savedSub?.cancel();
    super.dispose();
  }

  Future<void> _reload() async {
    if (!mounted) return;
    final f = SavedRecording.list();
    setState(() => _future = f);
    await f;
  }

  Future<void> _share(SavedRecording r) async {
    final files = [XFile(r.file.path, mimeType: 'audio/wav')];
    final meta = r.file.path.replaceAll(RegExp(r'\.wav$'), '.json');
    if (await File(meta).exists()) {
      files.add(XFile(meta, mimeType: 'application/json'));
    }
    await Share.shareXFiles(files, subject: r.name);
  }

  Future<void> _delete(SavedRecording r) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete recording?'),
        content: Text('${r.name} will be removed from this phone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: Text('Delete')),
        ],
      ),
    );
    if (ok == true) {
      await r.delete();
      await _reload();
    }
  }

  String _fmtDuration(Duration d) {
    String two(int v) => v.toString().padLeft(2, '0');
    final h = d.inHours;
    final m = d.inMinutes % 60;
    final s = d.inSeconds % 60;
    return h > 0 ? '$h:${two(m)}:${two(s)}' : '${two(m)}:${two(s)}';
  }

  String _fmtSize(int bytes) => bytes >= 1024 * 1024
      ? '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB'
      : '${(bytes / 1024).toStringAsFixed(0)} KB';

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<List<SavedRecording>>(
      future: _future,
      builder: (context, snap) {
        // Keep showing the old list while a reload runs.
        if (!snap.hasData && snap.connectionState != ConnectionState.done) {
          return Center(child: CircularProgressIndicator());
        }
        final items = snap.data ?? <SavedRecording>[];

        return RefreshIndicator(
          onRefresh: _reload,
          child: items.isEmpty
              ? ListView(
                  physics: AlwaysScrollableScrollPhysics(),
                  padding: EdgeInsets.all(32),
                  children: [
                    SizedBox(height: 60),
                    Icon(Icons.folder_open, color: context.faintText, size: 56),
                    SizedBox(height: 16),
                    Text(
                      'No recordings yet.\n\nWhile the device records, the sound is '
                      'saved here automatically (see "Save to phone" on the Device tab).',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: context.mutedText, height: 1.4),
                    ),
                  ],
                )
              : ListView.separated(
                  physics: AlwaysScrollableScrollPhysics(),
                  padding: EdgeInsets.all(12),
                  itemCount: items.length + 1,
                  separatorBuilder: (_, __) => Divider(color: context.borderColor, height: 1),
                  itemBuilder: (context, i) {
                    if (i == items.length) {
                      return Padding(
                        padding: EdgeInsets.only(top: 16),
                        child: Text('Folder: $_folder',
                            style: TextStyle(color: context.faintText, fontSize: 11)),
                      );
                    }
                    return _tile(items[i]);
                  },
                ),
        );
      },
    );
  }

  Widget _tile(SavedRecording r) {
    final rateKhz = r.sampleRate % 1000 == 0
        ? '${r.sampleRate ~/ 1000}'
        : (r.sampleRate / 1000).toStringAsFixed(1);
    final lostMs = r.sampleRate > 0 ? (r.framesLost * 1000) ~/ r.sampleRate : 0;
    return ListTile(
      contentPadding: EdgeInsets.symmetric(horizontal: 4),
      leading: Icon(Icons.graphic_eq, color: context.okColor),
      title: Text(r.name, style: TextStyle(color: context.textColor, fontSize: 14)),
      subtitle: Text(
        '${_fmtDuration(r.duration)}  ·  $rateKhz kHz '
        '${r.channels == 2 ? 'stereo' : 'mono'}  ·  ${_fmtSize(r.bytes)}'
        '${lostMs > 0 ? '  ·  $lostMs ms lost' : ''}',
        style: TextStyle(color: context.mutedText, fontSize: 12),
      ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconButton(
            icon: Icon(Icons.share, color: context.mutedText),
            tooltip: 'Share',
            onPressed: () => _share(r),
          ),
          IconButton(
            icon: Icon(Icons.delete_outline, color: context.faintText),
            tooltip: 'Delete',
            onPressed: () => _delete(r),
          ),
        ],
      ),
    );
  }
}
