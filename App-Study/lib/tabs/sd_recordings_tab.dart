import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../bs_events.dart';
import '../sd_playback.dart';
import '../theme.dart';

/// Recordings tab: record to the device's SD card, and the recordings on
/// the card (date, length, size). Tap one to copy it over Bluetooth and
/// play it on the phone. Copies are only kept in memory / the temporary
/// folder while the app runs; the recordings stay on the SD card.
///
/// Analyse (the chart icon) runs the board's bowel-sound classifier on a
/// recording on the card; the results appear under it, linked to playback.
///
/// Recording is independent of live audio (Live sound tab).
class SdRecordingsTab extends StatefulWidget {
  final BleAudioManager manager;
  final bool connected;

  /// True while this tab is on screen (the list loads when it opens).
  final bool active;

  const SdRecordingsTab({
    super.key,
    required this.manager,
    required this.connected,
    required this.active,
  });

  @override
  State<SdRecordingsTab> createState() => _SdRecordingsTabState();
}

class _SdRecordingsTabState extends State<SdRecordingsTab> {

  BleAudioManager get _m => widget.manager;

  // Record control
  bool _recBusy = false;
  String? _recError;
  String? _currentFile;
  Timer? _ticker;

  // File list
  List<SdRecording>? _files;
  bool _loading = false;
  String? _listError;

  // Copying and playing
  final Map<String, Uint8List> _copies = {};   // path -> WAV bytes (this session)
  String? _copyingPath;
  double _copyProgress = 0;
  String? _copyError;
  final AudioPlayer _player = AudioPlayer();
  String? _playingPath;
  PlayerState _playerState = PlayerState.stopped;
  Duration _position = Duration.zero;
  Duration _duration = Duration.zero;

  // Bowel-sound analysis on the board
  String? _analysingPath;
  int _anDoneMs = 0;
  int _anTotalMs = 0;
  int _anFound = 0;
  String? _anError;
  String? _anErrorPath;

  final List<StreamSubscription<dynamic>> _subs = [];

  @override
  void initState() {
    super.initState();
    _subs.add(_m.deviceStateStream.listen((_) {
      if (!mounted) return;
      setState(() => _recBusy = false);
      _updateTicker();
    }));
    _subs.add(_m.recordingFileStream.listen((path) {
      if (mounted) setState(() => _currentFile = path);
    }));
    _subs.add(_player.onPlayerStateChanged.listen((s) {
      if (mounted) setState(() => _playerState = s);
    }));
    _subs.add(_player.onPositionChanged.listen((p) {
      if (mounted) setState(() => _position = p);
    }));
    _subs.add(_player.onDurationChanged.listen((d) {
      if (mounted) setState(() => _duration = d);
    }));
    _subs.add(_player.onPlayerComplete.listen((_) {
      if (mounted) setState(() => _position = Duration.zero);
    }));
    _updateTicker();
    if (widget.active && widget.connected) _refresh();
  }

  @override
  void didUpdateWidget(SdRecordingsTab old) {
    super.didUpdateWidget(old);
    final opened = widget.active && !old.active;
    final connected = widget.connected && !old.connected;
    if (widget.active && widget.connected && (opened || connected || _files == null)) {
      _refresh();
    }
    if (!widget.connected && old.connected) {
      setState(() {
        _files = null;
        _currentFile = null;
      });
    }
  }

  @override
  void dispose() {
    for (final s in _subs) {
      s.cancel();
    }
    _ticker?.cancel();
    _player.dispose();
    super.dispose();
  }

  void _updateTicker() {
    _ticker?.cancel();
    _ticker = null;
    if (_m.isRecording) {
      _ticker = Timer.periodic(Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
    }
  }

  // ── Actions ─────────────────────────────────────────────────────────────

  Future<void> _refresh() async {
    if (_loading || !_m.canControl) return;
    setState(() {
      _loading = true;
      _listError = null;
    });
    try {
      final files = await _m.listRecordings();
      if (mounted) setState(() => _files = files);
    } catch (e) {
      if (mounted) setState(() => _listError = 'Could not read the SD card: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _toggleRecording() async {
    final wasRecording = _m.isRecording;
    setState(() {
      _recBusy = true;
      _recError = null;
    });
    try {
      if (wasRecording) {
        await _m.stopRecording();
        _refresh(); // the finished file appears in the list
      } else {
        await _m.startRecording();
      }
    } catch (e) {
      if (mounted) setState(() => _recError = '$e');
    } finally {
      if (mounted) setState(() => _recBusy = false);
    }
  }

  Future<void> _open(SdRecording rec) async {
    // Same file: play / pause.
    if (_playingPath == rec.path && _copies.containsKey(rec.path)) {
      if (_playerState == PlayerState.playing) {
        await _player.pause();
      } else {
        await _player.resume();
      }
      return;
    }
    if (_copyingPath != null) return;

    var bytes = _copies[rec.path];
    if (bytes == null) {
      setState(() {
        _copyingPath = rec.path;
        _copyProgress = 0;
        _copyError = null;
      });
      try {
        bytes = await _m.downloadRecording(rec, onProgress: (got, total) {
          if (mounted) setState(() => _copyProgress = total > 0 ? got / total : 0);
        });
        _copies
          ..clear() // keep one copy in memory: recordings are large
          ..[rec.path] = bytes;
      } catch (e) {
        if (mounted) {
          setState(() => _copyError = e is DeviceException ? '$e' : 'Copy stopped: $e');
        }
        return;
      } finally {
        if (mounted) setState(() => _copyingPath = null);
      }
    }

    await _player.stop();
    setState(() {
      _playingPath = rec.path;
      _position = Duration.zero;
      _duration = rec.duration;
    });
    await _player.play(await wavSource(bytes, rec.fileName));
  }

  Future<void> _analyse(SdRecording rec) async {
    if (_analysingPath != null || _copyingPath != null) return;
    setState(() {
      _analysingPath = rec.path;
      _anDoneMs = 0;
      _anTotalMs = rec.duration.inMilliseconds;
      _anFound = 0;
      _anError = null;
      _anErrorPath = null;
    });
    try {
      await _m.analyzeRecording(
        rec,
        onProgress: (done, total) {
          if (mounted) {
            setState(() {
              _anDoneMs = done;
              _anTotalMs = total;
            });
          }
        },
        onEvent: (e) {
          if (e.kept && mounted) setState(() => _anFound++);
        },
      );
    } catch (e) {
      if (mounted) {
        setState(() {
          _anError = e is DeviceException ? '$e' : 'Analysis stopped: $e';
          _anErrorPath = rec.path;
        });
      }
    } finally {
      if (mounted) setState(() => _analysingPath = null);
    }
  }

  /// Plays the recording from [ms] (copies it first if needed).
  Future<void> _seekTo(SdRecording rec, int ms) async {
    final at = Duration(milliseconds: ms);
    if (_playingPath == rec.path && _copies.containsKey(rec.path)) {
      await _player.seek(at);
      if (_playerState != PlayerState.playing) await _player.resume();
      if (mounted) setState(() => _position = at);
      return;
    }
    if (_analysingPath != null) return; // the board can't send while analysing
    await _open(rec);
    if (_playingPath == rec.path && _copies.containsKey(rec.path)) {
      await _player.seek(at);
      if (mounted) setState(() => _position = at);
    }
  }

  // ── UI ──────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    if (!widget.active) return SizedBox.shrink();

    if (!widget.connected) {
      return _centerMessage(Icons.sd_card_outlined,
          'Connect the device on the Device tab to record and see its recordings.');
    }
    if (!_m.canControl) {
      return _centerMessage(Icons.system_update,
          'Update the device firmware (↑ at the top) to record and see the SD card here.');
    }

    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
        children: [
          _recordCard(),
          SizedBox(height: 16),
          Row(
            children: [
              Expanded(
                child: Text('ON THE SD CARD',
                    style: TextStyle(
                        color: context.faintText,
                        fontSize: 11,
                        letterSpacing: 1.2,
                        fontWeight: FontWeight.w600)),
              ),
              IconButton(
                tooltip: 'Refresh',
                onPressed: _loading ? null : _refresh,
                icon: _loading
                    ? SizedBox(
                        width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                    : Icon(Icons.refresh, color: context.mutedText, size: 20),
              ),
            ],
          ),
          if (_listError != null) _note(_listError!, context.warnColor),
          if (_copyError != null) _note(_copyError!, context.warnColor),
          if (_files != null && _files!.isEmpty)
            _note('No recordings on the card yet.', context.mutedText),
          for (final f in _files ?? <SdRecording>[]) _fileTile(f),
        ],
      ),
    );
  }

  Widget _recordCard() {
    final recording = _m.isRecording;
    final since = _m.recordingSince;
    final elapsed = since == null ? '' : ' · ${_fmt(DateTime.now().difference(since))}';

    return Container(
      padding: EdgeInsets.fromLTRB(16, 12, 16, 14),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: recording ? context.recordColor.withOpacity(0.6) : context.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('RECORD TO SD CARD',
              style: TextStyle(
                  color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
          SizedBox(height: 8),
          Row(
            children: [
              Icon(recording ? Icons.fiber_manual_record : Icons.pause_circle_outline,
                  color: recording ? context.recordColor : context.mutedText, size: 18),
              SizedBox(width: 8),
              Expanded(
                child: Text(
                  recording ? 'Recording$elapsed' : 'Not recording',
                  style: TextStyle(
                      color: recording ? context.recordColor : context.mutedText,
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                      fontFeatures: [FontFeature.tabularFigures()]),
                ),
              ),
            ],
          ),
          if (recording && _currentFile != null)
            Padding(
              padding: EdgeInsets.only(top: 4),
              child: Text(_currentFile!, style: TextStyle(color: context.faintText, fontSize: 12)),
            ),
          SizedBox(height: 4),
          Text(
            recording
                ? 'Both microphones, 16 kHz, saved on the device. Turn on live audio on the Live sound tab to listen as well.'
                : 'Saves both microphones on the device\'s SD card. Live audio is separate (Live sound tab).',
            style: TextStyle(color: context.faintText, fontSize: 12),
          ),
          SizedBox(height: 12),
          SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              onPressed: _recBusy ? null : _toggleRecording,
              icon: _recBusy
                  ? SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : Icon(recording ? Icons.stop : Icons.fiber_manual_record),
              label: Text(recording ? 'Stop recording' : 'Start recording'),
              style: ElevatedButton.styleFrom(
                backgroundColor: context.recordColor,
                foregroundColor: context.colors.onError,
                padding: EdgeInsets.symmetric(vertical: 12),
              ),
            ),
          ),
          if (_recError != null) ...[
            SizedBox(height: 8),
            Text(_recError!, style: TextStyle(color: context.warnColor, fontSize: 12)),
          ],
        ],
      ),
    );
  }

  Widget _fileTile(SdRecording f) {
    final at = f.recordedAt;
    final title = at != null ? _fmtDate(at) : f.fileName;
    final copying = _copyingPath == f.path;
    final isCurrent = _playingPath == f.path;
    final playing = isCurrent && _playerState == PlayerState.playing;
    final copied = _copies.containsKey(f.path);
    final blocked = _m.isRecording && !copied;

    Widget trailing;
    if (copying) {
      trailing = SizedBox(
        width: 40,
        height: 40,
        child: Stack(alignment: Alignment.center, children: [
          CircularProgressIndicator(value: _copyProgress, strokeWidth: 3, color: context.okColor),
          IconButton(
            tooltip: 'Stop copying',
            iconSize: 16,
            onPressed: _m.cancelDownload,
            icon: Icon(Icons.close, color: context.mutedText),
          ),
        ]),
      );
    } else {
      trailing = IconButton(
        tooltip: playing ? 'Pause' : 'Play',
        onPressed: (blocked || (_copyingPath != null) || (_analysingPath != null && !copied))
            ? null
            : () => _open(f),
        icon: Icon(playing ? Icons.pause_circle_filled : Icons.play_circle_fill,
            size: 36, color: blocked ? context.faintText : context.okColor),
      );
    }

    // Bowel-sound analysis on the board
    final result = _m.bsFileResults[BleAudioManager.bsFileKey(f)];
    final analysing = _analysingPath == f.path;
    final micsOn = _m.isRecording || _m.isStreaming;
    final canAnalyse = !micsOn && _analysingPath == null && _copyingPath == null;
    final analyseButton = analysing
        ? IconButton(
            tooltip: 'Stop the analysis',
            onPressed: _m.cancelAnalysis,
            icon: Icon(Icons.close, color: context.mutedText),
          )
        : IconButton(
            tooltip: micsOn
                ? 'Stop recording and live sound to analyse'
                : (result == null ? 'Find bowel sounds' : 'Analyse again'),
            onPressed: canAnalyse ? () => _analyse(f) : null,
            icon: Icon(Icons.insights,
                color: canAnalyse ? (result == null ? context.mutedText : context.okColor) : context.faintText),
          );

    return Container(
      margin: EdgeInsets.only(bottom: 8),
      padding: EdgeInsets.fromLTRB(14, 8, 6, 8),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: isCurrent ? context.okColor.withOpacity(0.5) : context.borderColor),
      ),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title,
                        style: TextStyle(
                            color: context.textColor, fontSize: 15, fontWeight: FontWeight.w500)),
                    SizedBox(height: 2),
                    Text(
                      '${_fmt(f.duration)} · ${_fmtSize(f.sizeBytes)}'
                      '${at != null ? ' · ${f.fileName}' : ''}',
                      style: TextStyle(color: context.mutedText, fontSize: 12),
                    ),
                    if (copying)
                      Text('Copying from the device… ${(_copyProgress * 100).round()} %',
                          style: TextStyle(color: context.okColor, fontSize: 12)),
                    if (blocked)
                      Text('Stop the recording to play files.',
                          style: TextStyle(color: context.faintText, fontSize: 12)),
                  ],
                ),
              ),
              analyseButton,
              trailing,
            ],
          ),
          if (analysing) ...[
            const SizedBox(height: 4),
            LinearProgressIndicator(
              value: _anTotalMs > 0 ? (_anDoneMs / _anTotalMs).clamp(0.0, 1.0).toDouble() : null,
              color: context.okColor,
            ),
            const SizedBox(height: 4),
            Align(
              alignment: Alignment.centerLeft,
              child: Text(
                'The device is finding bowel sounds… ${_fmt(Duration(milliseconds: _anDoneMs))} / '
                '${_fmt(Duration(milliseconds: _anTotalMs))} · $_anFound found',
                style: TextStyle(color: context.okColor, fontSize: 12),
              ),
            ),
          ],
          if (_anErrorPath == f.path && _anError != null && !analysing)
            Align(
              alignment: Alignment.centerLeft,
              child: Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(_anError!, style: TextStyle(color: context.warnColor, fontSize: 12)),
              ),
            ),
          if (result != null && !analysing)
            BsFileResultView(
              result: result,
              position: (isCurrent && copied) ? _position : null,
              onSeek: (ms) => _seekTo(f, ms),
            ),
          if (isCurrent && copied)
            Row(
              children: [
                Text(_fmt(_position),
                    style: TextStyle(color: context.mutedText, fontSize: 11)),
                Expanded(
                  child: Slider(
                    value: _position.inMilliseconds
                        .clamp(0, _duration.inMilliseconds.clamp(1, 1 << 31))
                        .toDouble(),
                    max: _duration.inMilliseconds.clamp(1, 1 << 31).toDouble(),
                    activeColor: context.okColor,
                    onChanged: (v) => _player.seek(Duration(milliseconds: v.round())),
                  ),
                ),
                Text(_fmt(_duration),
                    style: TextStyle(color: context.mutedText, fontSize: 11)),
              ],
            ),
        ],
      ),
    );
  }

  Widget _note(String text, Color color) => Padding(
        padding: EdgeInsets.only(bottom: 8),
        child: Text(text, style: TextStyle(color: color, fontSize: 13)),
      );

  Widget _centerMessage(IconData icon, String text) => Center(
        child: Padding(
          padding: EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, color: context.faintText, size: 48),
              SizedBox(height: 12),
              Text(text,
                  textAlign: TextAlign.center,
                  style: TextStyle(color: context.mutedText, fontSize: 14)),
            ],
          ),
        ),
      );

  static String _fmt(Duration d) {
    final h = d.inHours;
    final m = (d.inMinutes % 60).toString().padLeft(h > 0 ? 2 : 1, '0');
    final s = (d.inSeconds % 60).toString().padLeft(2, '0');
    return h > 0 ? '$h:$m:$s' : '$m:$s';
  }

  static String _fmtSize(int bytes) {
    if (bytes >= 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(bytes / 1024).ceil()} KB';
  }

  static String _fmtDate(DateTime t) {
    String two(int v) => v.toString().padLeft(2, '0');
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return '${t.day} ${months[t.month - 1]} ${t.year}, ${two(t.hour)}:${two(t.minute)}:${two(t.second)}';
  }
}
