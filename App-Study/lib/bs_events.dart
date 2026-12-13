import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'ble_audio_manager.dart';
import 'theme.dart';

/// Bowel-sound types of Du et al. (Sensors 2018), in the firmware's order.
const List<String> kBsTypes = ['SB', 'MB', 'CRS', 'HS', 'CS', 'UNC'];

const Map<String, String> kBsTypeNames = {
  'SB': 'Single burst',
  'MB': 'Multiple bursts',
  'CRS': 'Continuous random sound',
  'HS': 'Harmonic sound',
  'CS': 'Combination',
  'UNC': 'Unclassified',
};

/// Share of each type in the paper (10 fasting participants).
const Map<String, double> kBsPaperPct = {'SB': 87.8, 'MB': 7.8, 'CRS': 3.5, 'HS': 0.9};

const List<Color> kBsColors = [
  Color(0xFF42A5F5), // SB  blue
  Color(0xFFFFA726), // MB  orange
  Color(0xFF66BB6A), // CRS green
  Color(0xFFEF5350), // HS  red
  Color(0xFFAB47BC), // CS  purple
  Color(0xFF9E9E9E), // UNC grey
];

const List<String> _rejectNames = ['', 'outside sound', 'click', 'too long'];

/// One event from the board's feature-based classifier (Events
/// characteristic, layout in ble_audio.h of the firmware).
class BsEvent {
  final int session;
  final int type; // 0..5, 0xFF = rejected
  final int reject; // 0 kept, 1 ambient, 2 click, 3 too long
  final int seq;
  final int startMs; // since the mics started
  final int durationMs;
  final int f0Hz; // 0 = none
  final int? harmonicDb;
  final int peakDb;
  final int ambientPct;
  final int pulses;
  final int analysedMs; // audio analysed in this session when sent
  final List<int> keptByType; // session totals, SB..UNC
  final DateTime receivedAt;

  BsEvent._(this.session, this.type, this.reject, this.seq, this.startMs, this.durationMs, this.f0Hz,
      this.harmonicDb, this.peakDb, this.ambientPct, this.pulses, this.analysedMs, this.keptByType,
      this.receivedAt);

  /// Parses a message; null if it isn't a version 1 message (version 0
  /// means the board has had no event since it started).
  static BsEvent? parse(List<int> data) {
    if (data.length < 36 || data[0] != 1) return null;
    final b = data is Uint8List ? data : Uint8List.fromList(data);
    final v = ByteData.sublistView(b);
    final h = v.getInt8(16);
    return BsEvent._(
      b[1],
      b[2],
      b[3],
      v.getUint32(4, Endian.little),
      v.getUint32(8, Endian.little),
      v.getUint16(12, Endian.little),
      v.getUint16(14, Endian.little),
      h == -128 ? null : h,
      v.getInt8(17),
      b[18],
      b[19],
      v.getUint32(20, Endian.little),
      [for (var t = 0; t < 6; t++) v.getUint16(24 + 2 * t, Endian.little)],
      DateTime.now(),
    );
  }

  bool get kept => reject == 0 && type < kBsTypes.length;
  String get typeCode => kept ? kBsTypes[type] : '-';
  String get rejectName => reject < _rejectNames.length ? _rejectNames[reject] : 'rejected';
  int get keptTotal => keptByType.fold(0, (a, b) => a + b);
}

/// Bowel sounds found by the board (signal features, no ML): what was heard
/// last, the session's totals and type mix, a 60 s timeline and the latest
/// events.
class BsEventsCard extends StatefulWidget {
  final BleAudioManager manager;
  final bool connected;

  const BsEventsCard({super.key, required this.manager, required this.connected});

  @override
  State<BsEventsCard> createState() => _BsEventsCardState();
}

class _BsEventsCardState extends State<BsEventsCard> {
  StreamSubscription<BsEvent>? _sub;
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    _sub = widget.manager.bsEventStream.listen((_) {
      if (mounted) setState(() {});
    });
    // "3 s ago" and the timeline move on between events.
    _tick = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _sub?.cancel();
    _tick?.cancel();
    super.dispose();
  }

  BleAudioManager get _m => widget.manager;
  bool get _micsOn => _m.isRecording || _m.isStreaming;

  /// Session time now, in ms since the mics started (board clock).
  int? get _nowMs {
    final last = _m.bsLatest;
    if (last == null) return null;
    final extra = _micsOn ? DateTime.now().difference(last.receivedAt).inMilliseconds : 0;
    return last.analysedMs + extra;
  }

  @override
  Widget build(BuildContext context) {
    final last = _m.bsLatest;
    final events = _m.bsEvents;
    final lastKept = events.lastWhere((e) => e.kept, orElse: () => _none);
    final hasKept = !identical(lastKept, _none);
    final nowMs = _nowMs;
    final total = last?.keptTotal ?? 0;

    // seconds since the last kept event, on the board's clock
    int? agoS;
    if (hasKept && nowMs != null && lastKept.session == last!.session) {
      agoS = ((nowMs - lastKept.startMs - lastKept.durationMs) / 1000).floor().clamp(0, 1 << 30).toInt();
    }

    final String headline;
    final String detail;
    final Color color;
    if (!widget.connected) {
      headline = 'Not connected';
      detail = 'Connect the device to see bowel sounds.';
      color = context.faintText;
    } else if (!_m.hasBsEvents) {
      headline = 'Not available';
      detail = 'Update the device firmware (3.1.0 or later) for bowel-sound detection on the board.';
      color = context.faintText;
    } else if (!_micsOn && last == null) {
      headline = 'Not listening';
      detail = 'Start a recording or live sound: the board listens while the microphones are on.';
      color = context.mutedText;
    } else if (!hasKept) {
      headline = _micsOn ? 'Listening…' : 'Stopped';
      detail = _micsOn ? 'No bowel sound yet. The first second is skipped.' : 'No bowel sounds in the last session.';
      color = context.mutedText;
    } else {
      final recent = agoS != null && agoS < 3 && _micsOn;
      headline = recent ? kBsTypeNames[lastKept.typeCode]! : (_micsOn ? 'Quiet' : 'Stopped');
      detail = recent
          ? 'Just heard (${lastKept.durationMs} ms${lastKept.pulses > 1 ? ', ${lastKept.pulses} pulses' : ''}).'
          : 'Last: ${kBsTypeNames[lastKept.typeCode]}${agoS != null ? ', ${_fmtAgo(agoS)} ago' : ''}.';
      color = recent ? kBsColors[lastKept.type] : context.textColor;
    }

    final perMin = _perMinute(total, nowMs);

    return Container(
      padding: const EdgeInsets.fromLTRB(16, 12, 8, 14),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: context.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text('BOWEL SOUNDS',
                  style: TextStyle(
                      color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
              const Spacer(),
              IconButton(
                icon: Icon(Icons.info_outline, color: context.faintText, size: 20),
                tooltip: 'What does this show?',
                onPressed: () => _showInfo(context),
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
          Text(headline, style: TextStyle(color: color, fontSize: 22, fontWeight: FontWeight.w700)),
          const SizedBox(height: 2),
          Padding(
            padding: const EdgeInsets.only(right: 8),
            child: Text(detail, style: TextStyle(color: context.mutedText, fontSize: 13)),
          ),
          if (last != null) ...[
            const SizedBox(height: 14),
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: Row(
                children: [
                  _Stat(label: 'Events', value: '$total', hint: 'this session'),
                  const SizedBox(width: 8),
                  _Stat(
                    label: 'Per minute',
                    value: perMin == null ? '—' : perMin.toStringAsFixed(perMin < 10 ? 1 : 0),
                    hint: perMin == null ? 'needs 10 s' : 'of ${_fmtAgo((nowMs! - 1000) ~/ 1000)} heard',
                  ),
                  const SizedBox(width: 8),
                  _Stat(
                    label: 'Last heard',
                    value: agoS == null ? '—' : (agoS < 2 ? 'now' : '${_fmtAgo(agoS)} ago'),
                    hint: hasKept ? lastKept.typeCode : 'none yet',
                  ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            Text('LAST 60 SECONDS', style: TextStyle(color: context.faintText, fontSize: 10, letterSpacing: 1)),
            const SizedBox(height: 4),
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: SizedBox(
                height: 40,
                width: double.infinity,
                child: CustomPaint(
                  painter: _TimelinePainter(
                    events.where((e) => e.session == last.session).toList(),
                    nowMs ?? 0,
                    context.borderColor,
                  ),
                ),
              ),
            ),
            const SizedBox(height: 14),
            Text('TYPES THIS SESSION', style: TextStyle(color: context.faintText, fontSize: 10, letterSpacing: 1)),
            const SizedBox(height: 6),
            for (var t = 0; t < kBsTypes.length; t++) _typeRow(context, t, last.keptByType[t], total),
            if (events.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text('LATEST', style: TextStyle(color: context.faintText, fontSize: 10, letterSpacing: 1)),
              const SizedBox(height: 4),
              for (final e in events.reversed.take(8)) _eventRow(context, e, nowMs),
            ],
          ],
        ],
      ),
    );
  }

  static final BsEvent _none = BsEvent._(0, 0xFF, 0, 0, 0, 0, 0, null, 0, 0, 0, 0, const [0, 0, 0, 0, 0, 0],
      DateTime.fromMillisecondsSinceEpoch(0));

  double? _perMinute(int total, int? nowMs) {
    if (nowMs == null) return null;
    final heardMs = nowMs - 1000; // the board skips the first second
    if (heardMs < 10000) return null;
    return total * 60000.0 / heardMs;
  }

  Widget _typeRow(BuildContext context, int t, int count, int total) {
    final pct = total == 0 ? 0.0 : 100.0 * count / total;
    final paper = kBsPaperPct[kBsTypes[t]];
    return Padding(
      padding: const EdgeInsets.only(right: 8, bottom: 5),
      child: Row(
        children: [
          SizedBox(
            width: 38,
            child: Text(kBsTypes[t],
                style: TextStyle(color: kBsColors[t], fontSize: 12, fontWeight: FontWeight.w700)),
          ),
          Expanded(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: pct / 100,
                minHeight: 8,
                color: kBsColors[t],
                backgroundColor: context.colors.surfaceContainerLowest,
              ),
            ),
          ),
          SizedBox(
            width: 92,
            child: Text(
              '$count  ${pct.toStringAsFixed(0)} %',
              textAlign: TextAlign.right,
              style: TextStyle(
                  color: context.textColor, fontSize: 12, fontFeatures: const [FontFeature.tabularFigures()]),
            ),
          ),
          SizedBox(
            width: 56,
            child: Text(
              paper == null ? '' : 'paper ${paper.toStringAsFixed(paper < 10 ? 1 : 0)}',
              textAlign: TextAlign.right,
              style: TextStyle(color: context.faintText, fontSize: 10),
            ),
          ),
        ],
      ),
    );
  }

  Widget _eventRow(BuildContext context, BsEvent e, int? nowMs) {
    final ago = (nowMs != null && e.session == _m.bsLatest?.session)
        ? ((nowMs - e.startMs) / 1000).floor().clamp(0, 1 << 30).toInt()
        : null;
    final details = <String>[
      '${e.durationMs} ms',
      if (e.pulses > 1) '${e.pulses} pulses',
      if (e.kept && e.type == 3 && e.f0Hz > 0) 'f0 ${e.f0Hz} Hz',
    ].join(' · ');
    return Padding(
      padding: const EdgeInsets.only(right: 8, bottom: 4),
      child: Row(
        children: [
          Container(
            width: 42,
            padding: const EdgeInsets.symmetric(vertical: 2),
            decoration: BoxDecoration(
              color: e.kept ? kBsColors[e.type].withOpacity(0.2) : context.colors.surfaceContainerLowest,
              borderRadius: BorderRadius.circular(4),
            ),
            child: Text(
              e.kept ? e.typeCode : '✕',
              textAlign: TextAlign.center,
              style: TextStyle(
                  color: e.kept ? kBsColors[e.type] : context.faintText, fontSize: 11, fontWeight: FontWeight.w700),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              e.kept ? details : 'Ignored: ${e.rejectName} · ${e.durationMs} ms',
              style: TextStyle(color: e.kept ? context.textColor : context.faintText, fontSize: 12),
              overflow: TextOverflow.ellipsis,
            ),
          ),
          Text(ago == null ? '' : '${_fmtAgo(ago)} ago',
              style: TextStyle(color: context.faintText, fontSize: 11)),
        ],
      ),
    );
  }

  static String _fmtAgo(int s) {
    if (s < 60) return '$s s';
    final m = s ~/ 60;
    if (m < 60) return '$m min';
    return '${m ~/ 60} h ${m % 60} min';
  }

  void _showInfo(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: context.colors.surfaceContainerHighest,
        title: Text('About bowel-sound detection', style: TextStyle(color: context.textColor, fontSize: 17)),
        content: SingleChildScrollView(
          child: Text(
            'While the microphones are on (recording or live sound), the board looks for bowel '
            'sounds in the body microphone using signal features only (no neural network), '
            'following Du et al., Sensors 2018:\n\n'
            'SB  single burst: one short pulse (up to 60 ms)\n'
            'MB  multiple bursts: a train of short pulses with gaps\n'
            'CRS continuous random sound: 200 ms or longer, no harmonics\n'
            'HS  harmonic sound: "whistling", harmonics of a 150-400 Hz tone\n'
            'CS  combination of the above in one event\n'
            'UNC continuous, 60-200 ms: no class in the paper\n\n'
            'Sounds that are loud on the outside (ambient) microphone, clicks such as typing '
            'or tapping, and sounds longer than 6 s (movement) are ignored.\n\n'
            'Totals count from when the microphones started. "Paper" is the share of each type '
            'the paper found in fasting participants.\n\n'
            'This is a research prototype, not a medical device.',
            style: TextStyle(color: context.mutedText, fontSize: 13, height: 1.4),
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('OK'))],
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  final String label;
  final String value;
  final String hint;

  const _Stat({required this.label, required this.value, required this.hint});

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        decoration: BoxDecoration(
          color: context.colors.surfaceContainerLowest,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: TextStyle(color: context.mutedText, fontSize: 11)),
            const SizedBox(height: 2),
            Text(value,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                    color: context.textColor,
                    fontSize: 20,
                    fontWeight: FontWeight.w600,
                    fontFeatures: const [FontFeature.tabularFigures()])),
            Text(hint,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(color: context.faintText, fontSize: 10)),
          ],
        ),
      ),
    );
  }
}

/// Events of the last 60 s, newest on the right; kept ones in their type's
/// colour, ignored ones as short grey marks.
class _TimelinePainter extends CustomPainter {
  final List<BsEvent> events;
  final int nowMs;
  final Color grid;

  _TimelinePainter(this.events, this.nowMs, this.grid);

  @override
  void paint(Canvas canvas, Size size) {
    const spanMs = 60000;
    final start = nowMs - spanMs;
    final line = Paint()
      ..color = grid
      ..strokeWidth = 1;
    canvas.drawLine(Offset(0, size.height - 1), Offset(size.width, size.height - 1), line);
    for (var s = 0; s <= 60; s += 10) {
      final x = size.width * s / 60;
      canvas.drawLine(Offset(x, size.height - 5), Offset(x, size.height - 1), line);
    }
    for (final e in events) {
      final end = e.startMs + e.durationMs;
      if (end < start) continue;
      final x0 = size.width * (e.startMs - start) / spanMs;
      final w = (size.width * e.durationMs / spanMs).clamp(2.0, size.width).toDouble();
      final paint = Paint()..color = e.kept ? kBsColors[e.type] : grid;
      final h = e.kept ? size.height - 4 : (size.height - 4) * 0.35;
      canvas.drawRRect(
        RRect.fromRectAndRadius(Rect.fromLTWH(x0, size.height - 3 - h, w, h), const Radius.circular(1.5)),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(_TimelinePainter old) => true;
}

// ── Results for a recording on the SD card ───────────────────────────────────

/// The board's classification of one recording (ANALYZE_FILE).
class BsFileResult {
  final String path;
  final List<BsEvent> events; // kept and ignored, in order
  final int analysedMs;
  final int totalMs;
  final List<int> keptByType; // SB..UNC

  const BsFileResult({
    required this.path,
    required this.events,
    required this.analysedMs,
    required this.totalMs,
    required this.keptByType,
  });

  int get kept => keptByType.fold(0, (a, b) => a + b);
  List<BsEvent> get keptEvents => events.where((e) => e.kept).toList();

  /// Per minute of analysed sound (the first second is skipped).
  double? get perMinute => analysedMs > 11000 ? kept * 60000.0 / (analysedMs - 1000) : null;
}

/// Summary, a timeline of the whole recording with the playback position,
/// and the list of events. Tap the timeline or an event to play from there.
class BsFileResultView extends StatefulWidget {
  final BsFileResult result;

  /// Playback position, or null when this recording isn't loaded.
  final Duration? position;

  /// Play / seek to a moment of the recording (ms).
  final void Function(int ms) onSeek;

  const BsFileResultView({super.key, required this.result, required this.position, required this.onSeek});

  @override
  State<BsFileResultView> createState() => _BsFileResultViewState();
}

class _BsFileResultViewState extends State<BsFileResultView> {
  bool _showList = false;
  bool _showIgnored = false;

  @override
  Widget build(BuildContext context) {
    final r = widget.result;
    final kept = r.keptEvents;
    final perMin = r.perMinute;
    final posMs = widget.position?.inMilliseconds;

    // the bowel sound under the playback position (with 0.3 s of slack)
    BsEvent? now;
    if (posMs != null) {
      for (final e in kept) {
        if (posMs >= e.startMs - 300 && posMs <= e.startMs + e.durationMs + 300) {
          now = e;
          break;
        }
      }
    }
    final shown = _showIgnored ? r.events : kept;

    return Padding(
      padding: const EdgeInsets.only(top: 6, right: 8, bottom: 4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${r.kept} bowel sound${r.kept == 1 ? '' : 's'}'
            '${perMin != null ? ' · ${perMin.toStringAsFixed(perMin < 10 ? 1 : 0)} per minute' : ''}',
            style: TextStyle(color: context.textColor, fontSize: 14, fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            children: [
              for (var t = 0; t < kBsTypes.length; t++)
                if (r.keptByType[t] > 0)
                  _chip(context, t, '${kBsTypes[t]} ${r.keptByType[t]} '
                      '(${(100 * r.keptByType[t] / r.kept).toStringAsFixed(0)} %)'),
              if (r.kept == 0) Text('None found.', style: TextStyle(color: context.mutedText, fontSize: 12)),
            ],
          ),
          const SizedBox(height: 10),
          LayoutBuilder(
            builder: (context, box) => GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapDown: (d) {
                final ms = (d.localPosition.dx / box.maxWidth * r.totalMs).round();
                widget.onSeek(ms.clamp(0, r.totalMs).toInt());
              },
              child: SizedBox(
                height: 44,
                width: box.maxWidth,
                child: CustomPaint(
                  painter: _FileTimelinePainter(r, posMs, context.borderColor, context.textColor),
                ),
              ),
            ),
          ),
          Row(
            children: [
              Text('0:00', style: TextStyle(color: context.faintText, fontSize: 10)),
              const Spacer(),
              Text(
                now != null
                    ? 'Now: ${kBsTypeNames[now.typeCode]} (${now.durationMs} ms)'
                    : 'Tap the timeline to play from there',
                style: TextStyle(
                    color: now != null ? kBsColors[now.type] : context.faintText,
                    fontSize: 11,
                    fontWeight: now != null ? FontWeight.w600 : FontWeight.normal),
              ),
              const Spacer(),
              Text(_mmss(r.totalMs), style: TextStyle(color: context.faintText, fontSize: 10)),
            ],
          ),
          if (r.events.isNotEmpty)
            Row(
              children: [
                TextButton.icon(
                  onPressed: () => setState(() => _showList = !_showList),
                  icon: Icon(_showList ? Icons.expand_less : Icons.expand_more, size: 18),
                  label: Text(_showList ? 'Hide events' : 'Show events (${kept.length})'),
                ),
                if (_showList && r.events.length > kept.length)
                  TextButton(
                    onPressed: () => setState(() => _showIgnored = !_showIgnored),
                    child: Text(_showIgnored
                        ? 'Hide ignored'
                        : 'Show ignored (${r.events.length - kept.length})'),
                  ),
              ],
            ),
          if (_showList)
            for (final e in shown.take(300))
              InkWell(
                onTap: () => widget.onSeek(e.startMs),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 3),
                  child: Row(
                    children: [
                      SizedBox(
                        width: 44,
                        child: Text(_mmss(e.startMs),
                            style: TextStyle(
                                color: identical(e, now) ? kBsColors[e.type] : context.mutedText,
                                fontSize: 12,
                                fontFeatures: const [FontFeature.tabularFigures()])),
                      ),
                      Container(
                        width: 40,
                        padding: const EdgeInsets.symmetric(vertical: 1),
                        decoration: BoxDecoration(
                          color: e.kept ? kBsColors[e.type].withOpacity(0.2) : context.colors.surfaceContainerLowest,
                          borderRadius: BorderRadius.circular(4),
                        ),
                        child: Text(e.kept ? e.typeCode : '✕',
                            textAlign: TextAlign.center,
                            style: TextStyle(
                                color: e.kept ? kBsColors[e.type] : context.faintText,
                                fontSize: 11,
                                fontWeight: FontWeight.w700)),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          e.kept
                              ? [
                                  '${e.durationMs} ms',
                                  if (e.pulses > 1) '${e.pulses} pulses',
                                  if (e.type == 3 && e.f0Hz > 0) 'f0 ${e.f0Hz} Hz',
                                ].join(' · ')
                              : 'Ignored: ${e.rejectName} · ${e.durationMs} ms',
                          style: TextStyle(color: e.kept ? context.textColor : context.faintText, fontSize: 12),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      Icon(Icons.play_arrow, size: 16, color: context.faintText),
                    ],
                  ),
                ),
              ),
          if (_showList && shown.length > 300)
            Text('… and ${shown.length - 300} more', style: TextStyle(color: context.faintText, fontSize: 11)),
        ],
      ),
    );
  }

  Widget _chip(BuildContext context, int t, String text) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        decoration: BoxDecoration(
          color: kBsColors[t].withOpacity(0.18),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Text(text, style: TextStyle(color: kBsColors[t], fontSize: 12, fontWeight: FontWeight.w600)),
      );

  static String _mmss(int ms) {
    final s = ms ~/ 1000;
    final h = s ~/ 3600;
    final m = (s % 3600) ~/ 60;
    final ss = (s % 60).toString().padLeft(2, '0');
    return h > 0 ? '$h:${m.toString().padLeft(2, '0')}:$ss' : '$m:$ss';
  }
}

/// The whole recording: kept events in their type's colour (height grows
/// with the level), ignored ones as low grey marks, and the playback
/// position as a line.
class _FileTimelinePainter extends CustomPainter {
  final BsFileResult r;
  final int? posMs;
  final Color grid;
  final Color cursor;

  _FileTimelinePainter(this.r, this.posMs, this.grid, this.cursor);

  @override
  void paint(Canvas canvas, Size size) {
    final total = r.totalMs <= 0 ? 1 : r.totalMs;
    final base = size.height - 2;
    canvas.drawLine(Offset(0, base), Offset(size.width, base), Paint()..color = grid);

    // loudest kept event sets the full height
    var maxDb = -200, minDb = 0;
    for (final e in r.events) {
      if (!e.kept) continue;
      if (e.peakDb > maxDb) maxDb = e.peakDb;
      if (e.peakDb < minDb) minDb = e.peakDb;
    }
    final span = (maxDb - minDb).clamp(1, 200).toInt();

    for (final e in r.events) {
      final x = size.width * e.startMs / total;
      final w = (size.width * e.durationMs / total).clamp(1.5, size.width).toDouble();
      final double h;
      if (e.kept) {
        h = (base - 4) * (0.35 + 0.65 * ((e.peakDb - minDb) / span).clamp(0.0, 1.0));
      } else {
        h = (base - 4) * 0.18;
      }
      canvas.drawRect(Rect.fromLTWH(x, base - h, w, h),
          Paint()..color = e.kept ? kBsColors[e.type] : grid);
    }

    if (posMs != null) {
      final x = size.width * posMs!.clamp(0, total).toInt() / total;
      canvas.drawLine(Offset(x, 0), Offset(x, size.height),
          Paint()
            ..color = cursor
            ..strokeWidth = 2);
    }
  }

  @override
  bool shouldRepaint(_FileTimelinePainter old) => old.posMs != posMs || !identical(old.r, r);
}
