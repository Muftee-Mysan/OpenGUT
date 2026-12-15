import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import 'bs_analysis.dart';
import 'files_tab.dart';
import 'opengut_ble.dart';
import 'study/study_service.dart';

/// Runs the board's bowel-sound analysis on one recording on its SD card and
/// shows the events as they arrive. The board reads the file itself, so
/// nothing is downloaded. The board must be idle (no mode running).
class AnalysisPage extends StatefulWidget {
  final OpenGutConnection connection;
  final SdFile file;

  const AnalysisPage({super.key, required this.connection, required this.file});

  @override
  State<AnalysisPage> createState() => _AnalysisPageState();
}

class _AnalysisPageState extends State<AnalysisPage> {
  final List<BsEvent> _events = [];
  final List<int> _counts = List.filled(kBsTypes.length, 0);
  int _rejected = 0;
  int _doneMs = 0;
  int _totalMs = 0;
  BsSummary? _summary;
  String? _error;
  bool _running = false;
  bool _cancelling = false;
  bool _showRejected = false;
  String? _savedTo;
  bool _loggedToStudy = false;
  final Stopwatch _clock = Stopwatch();
  Timer? _paint;

  @override
  void initState() {
    super.initState();
    _run();
  }

  @override
  void dispose() {
    _paint?.cancel();
    if (_running) widget.connection.cancelFile().catchError((_) {});
    super.dispose();
  }

  Future<void> _run() async {
    _events.clear();
    _counts.fillRange(0, _counts.length, 0);
    _rejected = 0;
    _doneMs = 0;
    _totalMs = 0;
    setState(() {
      _summary = null;
      _error = null;
      _savedTo = null;
      _running = true;
      _cancelling = false;
    });
    _clock
      ..reset()
      ..start();
    // Events can come quickly: repaint at most a few times a second.
    _paint = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (mounted) setState(() {});
    });

    try {
      final summary = await widget.connection.analyzeFile(
        widget.file.name,
        onProgress: (done, total) {
          _doneMs = done;
          _totalMs = total;
        },
        onEvent: (e) {
          _events.add(e);
          if (e.kept) {
            _counts[e.type]++;
          } else {
            _rejected++;
          }
        },
      );
      _summary = summary;
      _doneMs = summary.analysedMs;
      if (_totalMs < _doneMs) _totalMs = _doneMs;
      _addToStudy(summary);
    } on OpenGutException catch (e) {
      _error = switch (e.code) {
        -4 => 'Cancelled.',
        -134 => 'The board could not analyse this file. Analysis needs board firmware 2.0.0 '
            'or later, and a 16 kHz 16-bit recording.',
        -22 => 'This is not a WAV recording the board can read.',
        _ => e.toString(),
      };
    } catch (e) {
      _error = e.toString();
    } finally {
      _paint?.cancel();
      _clock.stop();
      if (mounted) setState(() => _running = false);
    }
  }

  /// Signed in to a study: the summary goes into this recording's session log.
  Future<void> _addToStudy(BsSummary summary) async {
    final m = StudyService.instance.current.value;
    if (m == null) return;
    try {
      final found = await StudyService.instance.addAnalysis(
        m,
        widget.file.name,
        events: summary.kept,
        perMinute: double.parse(summary.perMinute.toStringAsFixed(2)),
        analysedSec: summary.analysedMs ~/ 1000,
        byType: {for (var t = 0; t < kBsTypes.length; t++) kBsTypes[t]: summary.keptByType[t]},
      );
      if (found && mounted) setState(() => _loggedToStudy = true);
    } catch (e) {
      debugPrint('Could not add the analysis to the study: $e');
    }
  }

  Future<void> _cancel() async {
    setState(() => _cancelling = true);
    try {
      await widget.connection.cancelFile();
    } catch (_) {}
  }

  String get _baseName {
    final n = widget.file.name.split('/').last;
    return n.toLowerCase().endsWith('.wav') ? n.substring(0, n.length - 4) : n;
  }

  Future<void> _saveCsv() async {
    final dir = FilesTab.folder;
    try {
      await dir.create(recursive: true);
      final f = File('${dir.path}/${_baseName}_bs_events.csv');
      await f.writeAsString(bsEventsCsv(widget.file.name, _events));
      setState(() => _savedTo = f.path);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('Could not save: $e')));
      }
    }
  }

  static String _time(int ms) {
    final s = ms ~/ 1000;
    return '${s ~/ 60}:${(s % 60).toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final kept = _counts.fold(0, (a, b) => a + b);
    final fraction = _totalMs > 0 ? (_doneMs / _totalMs).clamp(0.0, 1.0) : null;
    final shown = _showRejected ? _events : _events.where((e) => e.kept).toList();

    return Scaffold(
      appBar: AppBar(title: Text('Analyse ${widget.file.displayName}')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (_running) ...[
                    LinearProgressIndicator(value: fraction),
                    const SizedBox(height: 8),
                    Row(children: [
                      Expanded(
                        child: Text(
                          _totalMs > 0
                              ? '${_time(_doneMs)} of ${_time(_totalMs)} analysed'
                              : 'Starting…',
                          style: theme.textTheme.bodySmall,
                        ),
                      ),
                      TextButton(onPressed: _cancelling ? null : _cancel, child: const Text('Cancel')),
                    ]),
                  ] else if (_error != null) ...[
                    Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
                    const SizedBox(height: 8),
                    OutlinedButton.icon(onPressed: _run, icon: const Icon(Icons.replay), label: const Text('Try again')),
                  ] else if (_summary != null) ...[
                    Text('${_summary!.kept} bowel sounds in ${_time(_summary!.analysedMs)}'
                        '  ·  ${_summary!.perMinute.toStringAsFixed(1)} per minute',
                        style: theme.textTheme.titleMedium),
                    const SizedBox(height: 4),
                    Text('$_rejected other sounds left out (outside sound, clicks, too long). '
                        'Took ${(_clock.elapsedMilliseconds / 1000).toStringAsFixed(0)} s.'
                        '${_loggedToStudy ? ' Added to the study log.' : ''}',
                        style: theme.textTheme.bodySmall),
                    const SizedBox(height: 8),
                    Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                      FilledButton.tonalIcon(
                        onPressed: _saveCsv,
                        icon: const Icon(Icons.save_alt),
                        label: const Text('Save CSV'),
                      ),
                      if (_savedTo != null) Text('Saved to $_savedTo', style: theme.textTheme.bodySmall),
                    ]),
                  ],
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Text('Sound types', style: theme.textTheme.titleSmall),
          const SizedBox(height: 4),
          for (var t = 0; t < kBsTypes.length; t++)
            _TypeRow(
              color: kBsColors[t],
              code: kBsTypes[t],
              name: kBsTypeNames[kBsTypes[t]]!,
              count: _counts[t],
              share: kept > 0 ? _counts[t] / kept : 0,
              paperPct: kBsPaperPct[kBsTypes[t]],
            ),
          const SizedBox(height: 8),
          Text(
            'Types come from signal features on the board (no machine learning) and are not yet '
            'validated against labelled recordings: treat them as a guide. "Paper" is the share '
            'in Du et al., Sensors 2018 (10 fasting adults).',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 12),
          Row(children: [
            Expanded(child: Text('Events (${shown.length})', style: theme.textTheme.titleSmall)),
            const Text('Show left out'),
            Switch(value: _showRejected, onChanged: (v) => setState(() => _showRejected = v)),
          ]),
          for (final e in shown.reversed.take(300)) _EventTile(event: e),
          if (shown.length > 300)
            Padding(
              padding: const EdgeInsets.all(8),
              child: Text('Showing the latest 300. Save the CSV for all of them.',
                  style: theme.textTheme.bodySmall, textAlign: TextAlign.center),
            ),
        ],
      ),
    );
  }
}

class _TypeRow extends StatelessWidget {
  final Color color;
  final String code;
  final String name;
  final int count;
  final double share;
  final double? paperPct;

  const _TypeRow({
    required this.color,
    required this.code,
    required this.name,
    required this.count,
    required this.share,
    required this.paperPct,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(children: [
        SizedBox(width: 40, child: Text(code, style: theme.textTheme.labelLarge?.copyWith(color: color))),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(name, style: theme.textTheme.bodyMedium),
            const SizedBox(height: 2),
            LinearProgressIndicator(
              value: share,
              color: color,
              backgroundColor: color.withValues(alpha: 0.15),
              minHeight: 6,
            ),
          ]),
        ),
        SizedBox(
          width: 88,
          child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
            Text('$count  (${(share * 100).toStringAsFixed(0)}%)', style: theme.textTheme.bodyMedium),
            if (paperPct != null) Text('paper $paperPct%', style: theme.textTheme.bodySmall),
          ]),
        ),
      ]),
    );
  }
}

class _EventTile extends StatelessWidget {
  final BsEvent event;

  const _EventTile({required this.event});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final e = event;
    final s = e.startMs / 1000;
    final details = [
      '${e.durationMs} ms',
      if (e.pulses > 0) '${e.pulses} pulse${e.pulses == 1 ? '' : 's'}',
      if (e.f0Hz > 0) '${e.f0Hz} Hz',
      '${e.peakDb} dB',
    ].join(' · ');
    return Opacity(
      opacity: e.kept ? 1 : 0.5,
      child: ListTile(
        dense: true,
        leading: CircleAvatar(
          radius: 18,
          backgroundColor: e.color.withValues(alpha: 0.2),
          child: Text(e.kept ? e.typeCode : '–',
              style: theme.textTheme.labelSmall?.copyWith(color: e.color, fontWeight: FontWeight.bold)),
        ),
        title: Text(e.kept ? kBsTypeNames[e.typeCode]! : 'Left out: ${e.rejectName}'),
        subtitle: Text(details),
        trailing: Text('${(s ~/ 60)}:${(s % 60).toStringAsFixed(1).padLeft(4, '0')}'),
      ),
    );
  }
}
