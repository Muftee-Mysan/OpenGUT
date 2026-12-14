import 'dart:async';

import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../bs_events.dart';
import '../study/session_form.dart';
import '../study/session_tracker.dart';
import '../study/study_models.dart';
import '../study/study_service.dart';
import '../theme.dart';

/// Recordings tab: record to the device's SD card, with the position, meal
/// and feelings for the recording. While recording, the details can be
/// updated and comments added; each is logged with its time into the
/// recording. The recordings on the card show what was logged with them.
/// While recording, Live analysis lets the board find bowel sounds as they
/// happen; when a recording stops, the board analyses the whole file and the
/// results appear here (and on the Analysis tab).
///
/// Recording is independent of live audio (Live sound tab).
class SdRecordingsTab extends StatefulWidget {
  final BleAudioManager manager;
  final bool connected;

  /// True while this tab is on screen (the list loads when it opens).
  final bool active;

  /// The study session log (details for the recording, updates).
  final SessionTracker tracker;

  /// Not used any more (files are opened from the Analysis tab); kept so
  /// existing callers still build.
  final void Function(SdRecording rec)? onOpen;

  const SdRecordingsTab({
    super.key,
    required this.manager,
    required this.connected,
    required this.active,
    required this.tracker,
    this.onOpen,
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

  // Live analysis (while recording) and the analysis after it stops
  bool _liveBusy = false;
  String? _liveError;
  SdRecording? _autoRec;
  bool _autoRunning = false;
  int _autoDone = 0;
  int _autoTotal = 0;
  String? _autoError;
  BsFileResult? _autoResult;

  // Session logs of my recordings, by their file on the card
  final Map<String, SessionLog> _logs = {};
  StreamSubscription<List<SessionLog>>? _logSub;
  final Set<String> _expanded = {};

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
    _subs.add(_m.bsEventStream.listen((_) {
      if (mounted) setState(() {});
    }));
    _updateTicker();
    widget.tracker.addListener(_onTracker);
    _listenLogs();
    if (widget.active && widget.connected) _refresh();
  }

  void _onTracker() {
    if (mounted) setState(() {});
  }

  void _listenLogs() {
    _logSub?.cancel();
    _logSub = StudyService.instance.mySessions(widget.tracker.membership).listen((list) {
      if (!mounted) return;
      setState(() {
        _logs.clear();
        for (final l in list) {
          final f = l.phoneFile;
          if (f != null && f.isNotEmpty) _logs.putIfAbsent(f, () => l); // newest first
        }
      });
    }, onError: (_) {});
  }

  @override
  void didUpdateWidget(SdRecordingsTab old) {
    super.didUpdateWidget(old);
    if (old.tracker != widget.tracker) {
      old.tracker.removeListener(_onTracker);
      widget.tracker.addListener(_onTracker);
    }
    if (old.tracker.membership.org.id != widget.tracker.membership.org.id) _listenLogs();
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
    _logSub?.cancel();
    widget.tracker.removeListener(_onTracker);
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
        final path = _currentFile;
        await _m.stopRecording();
        await _refresh(); // the finished file appears in the list
        unawaited(_analyseFinished(path));
      } else {
        setState(() {
          _autoRec = null;
          _autoResult = null;
          _autoError = null;
        });
        await _m.startRecording();
      }
    } catch (e) {
      if (mounted) setState(() => _recError = '$e');
    } finally {
      if (mounted) setState(() => _recBusy = false);
    }
  }

  Future<void> _setLive(bool on) async {
    setState(() {
      _liveBusy = true;
      _liveError = null;
    });
    try {
      await _m.setLiveAnalysis(on);
    } catch (e) {
      if (mounted) setState(() => _liveError = '$e');
    } finally {
      if (mounted) setState(() => _liveBusy = false);
    }
  }

  /// The board analyses the recording that just stopped (the newest file if
  /// its name isn't known, e.g. after reconnecting).
  Future<void> _analyseFinished(String? path) async {
    var files = _files ?? const <SdRecording>[];
    if (path != null && !files.any((f) => f.path == path)) {
      // the list was read before the file was closed: read it again
      try {
        files = await _m.listRecordings();
        if (mounted) setState(() => _files = files);
      } catch (_) {}
    }
    if (files.isEmpty || !mounted) return;
    final rec = files.firstWhere((f) => f.path == path, orElse: () => files.first);
    setState(() {
      _autoRec = rec;
      _autoRunning = true;
      _autoDone = 0;
      _autoTotal = rec.duration.inMilliseconds;
      _autoError = null;
      _autoResult = null;
    });
    // a live analysis may still be finishing on the board: try again shortly
    for (var attempt = 0; attempt < 5; attempt++) {
      try {
        final r = await _m.analyzeRecording(rec, onProgress: (done, total) {
          if (mounted) {
            setState(() {
              _autoDone = done;
              _autoTotal = total;
            });
          }
        });
        if (mounted) setState(() => _autoResult = r);
        break;
      } on DeviceException catch (e) {
        if (e.code == -16 && attempt < 4) {
          await Future<void>.delayed(const Duration(seconds: 1));
          continue;
        }
        if (mounted) setState(() => _autoError = '$e');
        break;
      } catch (e) {
        if (mounted) setState(() => _autoError = 'Analysis stopped: $e');
        break;
      }
    }
    if (mounted) setState(() => _autoRunning = false);
  }

  /// Position / meal / feelings: before recording for the next one, while
  /// recording as a timed update.
  Future<void> _editDetails() async {
    final t = widget.tracker;
    final result = await showSessionForm(context, t.membership, t.context,
        prompt: t.active ? 'What changed? Saved with the time into the recording.' : null);
    if (result != null) t.updateContext(result);
  }

  Future<void> _addComment() async {
    final controller = TextEditingController();
    final t = widget.tracker;
    final at = t.startedAt == null ? 0 : DateTime.now().difference(t.startedAt!).inSeconds;
    final text = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Comment at ${fmtOffset(at)}'),
        content: TextField(
          controller: controller,
          autofocus: true,
          maxLines: 3,
          minLines: 1,
          textCapitalization: TextCapitalization.sentences,
          decoration: InputDecoration(hintText: 'e.g. stomach cramps, had a glass of water'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(ctx, controller.text), child: Text('Save')),
        ],
      ),
    );
    if (text != null) t.addComment(text);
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
          if (!_m.isRecording && (_autoRunning || _autoResult != null || _autoError != null)) ...[
            SizedBox(height: 12),
            _lastAnalysisCard(),
          ],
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
          if (recording) ...[
            SizedBox(height: 12),
            _liveAnalysisRow(),
          ],
          SizedBox(height: 12),
          _detailsSection(recording),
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

  /// "Live analysis" switch with what it has found so far.
  Widget _liveAnalysisRow() {
    final on = _m.isLiveAnalysing;
    final last = _m.bsLatest;
    final found = last?.keptTotal ?? 0;
    final types = last == null
        ? ''
        : [
            for (var t = 0; t < kBsTypes.length; t++)
              if (last.keptByType[t] > 0) '${kBsTypes[t]} ${last.keptByType[t]}',
          ].join(', ');

    return Container(
      padding: EdgeInsets.fromLTRB(12, 6, 4, 6),
      decoration: BoxDecoration(
        color: context.colors.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.insights, size: 20, color: on ? context.okColor : context.mutedText),
              SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('Live analysis',
                        style: TextStyle(color: context.textColor, fontSize: 14, fontWeight: FontWeight.w600)),
                    Text(
                      on
                          ? (found == 0
                              ? 'Listening for bowel sounds…'
                              : '$found bowel sound${found == 1 ? '' : 's'} so far · $types')
                          : (last != null && found > 0
                              ? 'Off · found $found ($types). The whole recording is analysed when you stop.'
                              : 'Find bowel sounds while recording. The whole recording is analysed when you stop.'),
                      style: TextStyle(color: on ? context.okColor : context.faintText, fontSize: 12),
                    ),
                  ],
                ),
              ),
              _liveBusy
                  ? Padding(
                      padding: EdgeInsets.all(14),
                      child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
                    )
                  : Switch(value: on, onChanged: _setLive),
            ],
          ),
          if (_liveError != null)
            Padding(
              padding: EdgeInsets.only(bottom: 4),
              child: Text(_liveError!, style: TextStyle(color: context.warnColor, fontSize: 12)),
            ),
        ],
      ),
    );
  }

  /// The board's analysis of the recording that just stopped.
  Widget _lastAnalysisCard() {
    final rec = _autoRec;
    final r = _autoResult;
    final perMin = r?.perMinute;

    return Container(
      padding: EdgeInsets.fromLTRB(16, 12, 16, 12),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: context.okColor.withOpacity(0.5)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('BOWEL SOUNDS IN THE LAST RECORDING',
              style: TextStyle(
                  color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
          if (rec != null)
            Text(rec.fileName, style: TextStyle(color: context.faintText, fontSize: 12)),
          SizedBox(height: 8),
          if (_autoRunning) ...[
            LinearProgressIndicator(
              value: _autoTotal > 0 ? (_autoDone / _autoTotal).clamp(0.0, 1.0).toDouble() : null,
              color: context.okColor,
            ),
            SizedBox(height: 4),
            Text(
              'The device is analysing the recording… '
              '${_fmt(Duration(milliseconds: _autoDone))} / ${_fmt(Duration(milliseconds: _autoTotal))}',
              style: TextStyle(color: context.okColor, fontSize: 12),
            ),
          ] else if (_autoError != null)
            Text(_autoError!, style: TextStyle(color: context.warnColor, fontSize: 12))
          else if (r != null) ...[
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text('${r.kept}',
                    style: TextStyle(
                        color: context.textColor, fontSize: 28, fontWeight: FontWeight.w700, height: 1)),
                SizedBox(width: 6),
                Expanded(
                  child: Text(
                    'bowel sound${r.kept == 1 ? '' : 's'}'
                    '${perMin != null ? '  ·  ${perMin.toStringAsFixed(perMin < 10 ? 1 : 0)} per minute' : ''}',
                    style: TextStyle(color: context.mutedText, fontSize: 14),
                  ),
                ),
              ],
            ),
            SizedBox(height: 6),
            Wrap(
              spacing: 12,
              children: [
                for (var t = 0; t < kBsTypes.length; t++)
                  Text.rich(TextSpan(children: [
                    TextSpan(
                        text: '${kBsTypes[t]} ',
                        style: TextStyle(color: kBsColors[t], fontWeight: FontWeight.w700, fontSize: 12)),
                    TextSpan(text: '${r.keptByType[t]}', style: TextStyle(color: context.textColor, fontSize: 12)),
                  ])),
              ],
            ),
            if (widget.onOpen != null && rec != null)
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  onPressed: () => widget.onOpen!(rec),
                  icon: Icon(Icons.insights, size: 18),
                  label: Text('See the chart'),
                ),
              ),
          ],
        ],
      ),
    );
  }

  /// Position / meal / feelings for the recording, and while recording the
  /// updates and comments so far, with buttons to add more.
  Widget _detailsSection(bool recording) {
    final t = widget.tracker;
    final ctx = t.context;
    final start = t.startContext;

    return Container(
      width: double.infinity,
      padding: EdgeInsets.fromLTRB(12, 10, 8, 8),
      decoration: BoxDecoration(
        color: context.colors.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!recording) ...[
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Position, meal and feelings',
                          style: TextStyle(color: context.faintText, fontSize: 11)),
                      SizedBox(height: 2),
                      Text(ctx.isEmpty ? 'Not set' : ctx.summary,
                          style: TextStyle(
                              color: ctx.isEmpty ? context.warnColor : context.textColor, fontSize: 14)),
                    ],
                  ),
                ),
                TextButton(onPressed: _editDetails, child: Text(ctx.isEmpty ? 'Set' : 'Change')),
              ],
            ),
            Text('You can update them and add comments while recording.',
                style: TextStyle(color: context.faintText, fontSize: 11)),
          ] else ...[
            Text('DURING THIS RECORDING',
                style: TextStyle(color: context.faintText, fontSize: 10, letterSpacing: 1)),
            SizedBox(height: 6),
            _timelineRow('0:00', 'Start', (start ?? ctx).isEmpty ? 'No details set' : (start ?? ctx).summary,
                start?.notes.trim() ?? ''),
            ...() {
              final s0 = start ?? ctx;
              final what = describeChanges(s0.posture, s0.meal, s0.moods.toList(), t.changes);
              return [
                for (var i = 0; i < t.changes.length; i++)
                  _timelineRow(fmtOffset(t.changes[i].offsetSec), t.changes[i].details ? 'Update' : 'Comment',
                      what[i], t.changes[i].comment),
              ];
            }(),
            SizedBox(height: 6),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _editDetails,
                    icon: Icon(Icons.tune, size: 18),
                    label: Text('Update details'),
                  ),
                ),
                SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _addComment,
                    icon: Icon(Icons.add_comment_outlined, size: 18),
                    label: Text('Add comment'),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  /// "12:05  Update   Lying down · Tired" / "  "Cramps"".
  Widget _timelineRow(String time, String kind, String details, String comment) {
    final isComment = kind == 'Comment';
    return Padding(
      padding: EdgeInsets.only(bottom: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 52,
            child: Text(time,
                style: TextStyle(
                    color: context.mutedText, fontSize: 12, fontFeatures: [FontFeature.tabularFigures()])),
          ),
          Icon(
            kind == 'Start'
                ? Icons.play_arrow
                : (isComment ? Icons.chat_bubble_outline : Icons.tune),
            size: 14,
            color: kind == 'Start' ? context.okColor : context.mutedText,
          ),
          SizedBox(width: 6),
          Expanded(
            child: Text.rich(
              TextSpan(children: [
                if (details.isNotEmpty)
                  TextSpan(text: details, style: TextStyle(color: context.textColor, fontSize: 12)),
                if (details.isNotEmpty && comment.isNotEmpty) TextSpan(text: '\n'),
                if (comment.isNotEmpty)
                  TextSpan(
                      text: '"$comment"',
                      style: TextStyle(color: context.mutedText, fontSize: 12, fontStyle: FontStyle.italic)),
              ]),
            ),
          ),
        ],
      ),
    );
  }

  Widget _fileTile(SdRecording f) {
    final at = f.recordedAt;
    final title = at != null ? _fmtDate(at) : f.fileName;
    final log = _logs[f.path];
    final open = _expanded.contains(f.path);
    final updates = log?.changes ?? const <ContextChange>[];
    final startSummary = log == null
        ? ''
        : [
            if (log.posture != null) log.posture!,
            if (log.meal != null) log.meal!,
            if (log.moods.isNotEmpty) log.moods.join(', '),
          ].join('  ·  ');

    return Container(
      margin: EdgeInsets.only(bottom: 8),
      padding: EdgeInsets.fromLTRB(14, 10, 14, 10),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: context.borderColor),
      ),
      child: InkWell(
        onTap: log == null
            ? null
            : () => setState(() => open ? _expanded.remove(f.path) : _expanded.add(f.path)),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(title,
                      style: TextStyle(color: context.textColor, fontSize: 15, fontWeight: FontWeight.w500)),
                ),
                if (log != null && (updates.isNotEmpty || log.notes.trim().isNotEmpty))
                  Icon(open ? Icons.expand_less : Icons.expand_more, color: context.mutedText, size: 20),
              ],
            ),
            SizedBox(height: 2),
            Text(
              '${_fmt(f.duration)} · ${_fmtSize(f.sizeBytes)}'
              '${at != null ? ' · ${f.fileName}' : ''}',
              style: TextStyle(color: context.mutedText, fontSize: 12),
            ),
            SizedBox(height: 4),
            if (log == null)
              Text('No details logged with this recording.',
                  style: TextStyle(color: context.faintText, fontSize: 12))
            else ...[
              Text(
                startSummary.isEmpty ? 'No position, meal or feelings set' : startSummary,
                style: TextStyle(color: startSummary.isEmpty ? context.faintText : context.textColor, fontSize: 13),
              ),
              if (updates.isNotEmpty && !open)
                Text(
                  '${updates.length} update${updates.length == 1 ? '' : 's'} during the recording'
                  ' (tap to see when)',
                  style: TextStyle(color: context.okColor, fontSize: 12),
                ),
              if (open) ...[
                SizedBox(height: 6),
                _timelineRow('0:00', 'Start', startSummary.isEmpty ? 'No details set' : startSummary, log.notes.trim()),
                ...() {
                  final what = describeChanges(log.posture, log.meal, log.moods, updates);
                  return [
                    for (var i = 0; i < updates.length; i++)
                      _timelineRow(fmtOffset(updates[i].offsetSec), updates[i].details ? 'Update' : 'Comment',
                          what[i], updates[i].comment),
                  ];
                }(),
              ],
            ],
          ],
        ),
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
