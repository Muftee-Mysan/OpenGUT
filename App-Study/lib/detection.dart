import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'postprocess.dart';
import 'theme.dart';

/// One result from the board's bowel-sound model (Detect characteristic).
///
/// Message layout (version 1, see bs_detect.h in the firmware):
///   [0] version  [1] threshold  [2..3] u16 seq  [4..7] u32 first frame
///   [8] n frames [9] hop        [10..11] u16 inference ms  [12..] n probs
class DetectionResult {
  final int seq;
  final int firstFrame;
  final int hop;
  final int threshold; // 0..255
  final int inferenceMs;
  final Uint8List probs; // 0..255 per frame
  final DateTime receivedAt;

  DetectionResult._(this.seq, this.firstFrame, this.hop, this.threshold,
      this.inferenceMs, this.probs, this.receivedAt);

  /// Parses a notification. Returns null if it isn't a valid v1 message.
  static DetectionResult? parse(List<int> data) {
    if (data.length < 12 || data[0] != 1) return null;
    final b = data is Uint8List ? data : Uint8List.fromList(data);
    final v = ByteData.sublistView(b);
    final n = b[8];
    if (b.length < 12 + n) return null;
    return DetectionResult._(
      v.getUint16(2, Endian.little),
      v.getUint32(4, Endian.little),
      b[9],
      b[1],
      v.getUint16(10, Endian.little),
      Uint8List.fromList(b.sublist(12, 12 + n)),
      DateTime.now(),
    );
  }

  /// Frames at or above the threshold.
  int get hits => probs.where((p) => p >= threshold).length;

  /// Highest probability in the window, 0..1.
  double get peak => probs.isEmpty ? 0 : probs.reduce((a, b) => a > b ? a : b) / 255.0;

  bool get detected => hits > 0;

  Map<String, Object> toJson() => {
        'seq': seq,
        'firstFrame': firstFrame,
        'receivedAt': receivedAt.toIso8601String(),
        'threshold': threshold,
        'inferenceMs': inferenceMs,
        'probs': probs.toList(),
      };
}

/// Applies the training project's post-processing ([kTunedPostProcess])
/// across the recent windows. Windows that follow each other without a gap
/// (the board skips some when it is busy) are joined first, so smoothing,
/// hysteresis and gap bridging work across window edges, exactly as on a
/// whole recording. Returns, per window, the final frame labels.
List<List<bool>> postprocessHistory(List<DetectionResult> history,
    [PostProcessParams params = kTunedPostProcess]) {
  final result = <List<bool>>[];
  var i = 0;
  while (i < history.length) {
    // One run of back-to-back windows.
    var j = i + 1;
    while (j < history.length &&
        history[j].firstFrame == history[j - 1].firstFrame + history[j - 1].probs.length) {
      j++;
    }
    final raw = <double>[
      for (var k = i; k < j; k++)
        for (final p in history[k].probs) p / 255.0
    ];
    final labels = postprocess(raw, params).labels;
    var offset = 0;
    for (var k = i; k < j; k++) {
      final n = history[k].probs.length;
      result.add(labels.sublist(offset, offset + n));
      offset += n;
    }
    i = j;
  }
  return result;
}

/// Running totals for one recording: how many bowel-sound events were
/// found, over how many seconds of analysed audio, and when the last one was.
///
/// The board classifies 1 s windows but skips some when it is busy, so the
/// rate is per minute of *analysed* audio, not of wall-clock time.
class DetectionSession {
  int events = 0;
  int analysedFrames = 0; // 10 ms frames the model looked at
  DateTime? lastEventAt;
  DateTime? lastResultAt;

  void reset() {
    events = 0;
    analysedFrames = 0;
    lastEventAt = null;
    lastResultAt = null;
  }

  /// Call after a new window was appended to [history].
  void update(List<DetectionResult> history) {
    if (history.isEmpty) return;
    final cur = history.last;
    analysedFrames += cur.probs.length;
    lastResultAt = cur.receivedAt;

    final labels = postprocessHistory(history);
    final events = eventsFromLabels(labels.last);
    if (events.isEmpty) return;

    // An event that starts at the very first frame of this window and
    // continues one from the previous (back-to-back) window is the same
    // event: don't count it twice.
    var count = events.length;
    if (history.length >= 2 && events.first[0] == 0) {
      final prev = history[history.length - 2];
      final prevLabels = labels[labels.length - 2];
      final backToBack = cur.firstFrame == prev.firstFrame + prev.probs.length;
      if (backToBack && prevLabels.isNotEmpty && prevLabels.last) count -= 1;
    }
    this.events += count;
    lastEventAt = cur.receivedAt;
  }

  double get analysedSeconds => analysedFrames / 100.0;

  /// Events per minute of analysed audio, once there is enough to say.
  double? get perMinute => analysedSeconds >= 10 ? events * 60.0 / analysedSeconds : null;
}

String _ago(DateTime? t) {
  if (t == null) return '—';
  final s = DateTime.now().difference(t).inSeconds;
  if (s < 2) return 'just now';
  if (s < 60) return '$s s ago';
  final m = s ~/ 60;
  if (m < 60) return '$m min ago';
  return '${m ~/ 60} h ago';
}

const Color kEventColor = Color(0xFFFF7043);
const Color kQuietColor = Color(0xFF26A69A);

/// Main detection card: what the gut is doing right now, session totals,
/// and a timeline of the recent model output.
class DetectionCard extends StatelessWidget {
  final List<DetectionResult> history; // oldest first
  final DetectionSession session;
  final bool recording;
  final bool connected;

  const DetectionCard({
    super.key,
    required this.history,
    required this.session,
    required this.recording,
    required this.connected,
  });

  void _showInfo(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: context.colors.surfaceContainerHighest,
        title: Text('About bowel-sound detection',
            style: TextStyle(color: context.textColor, fontSize: 17)),
        content: SingleChildScrollView(
          child: Text(
            'The device listens with its right microphone and runs a small neural '
            'network on the board. Every second of sound is split into 100 short '
            'slices of 10 ms; for each slice the network estimates how likely it is '
            'to be a bowel sound.\n\n'
            'Timeline: each bar is one 10 ms slice. Bar height is the likelihood '
            '(bottom 0%, top 100%). Orange bars are slices that form a bowel-sound '
            'event after clean-up (smoothing, minimum length); teal is background. '
            'Thin vertical lines separate 1-second results; the board may skip '
            'some seconds when it is busy, so results are not always back to back.\n\n'
            'Events: separate bowel sounds found since the recording started. '
            'Per minute: events per minute of analysed sound.\n\n'
            'Keep the device still on the skin: tapping, rubbing or talking near the '
            'microphone can also be detected as bowel sounds.\n\n'
            'This is a research prototype, not a medical device.',
            style: TextStyle(color: context.mutedText, fontSize: 13, height: 1.4),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(), child: Text('OK')),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final last = history.isEmpty ? null : history.last;
    final labels = postprocessHistory(history);
    final lastLabels = labels.isEmpty ? <bool>[] : labels.last;
    final activeNow = eventsFromLabels(lastLabels).isNotEmpty;

    // Headline: one plain sentence for the current state.
    final String headline;
    final String detail;
    final Color color;
    final IconData icon;
    if (!connected) {
      headline = 'Not connected';
      detail = 'Connect the device to see bowel-sound activity.';
      color = context.faintText;
      icon = Icons.hearing_disabled;
    } else if (!recording && last == null) {
      headline = 'Not recording';
      detail = 'Tap Record on the Device tab to start.';
      color = context.mutedText;
      icon = Icons.pause_circle_outline;
    } else if (last == null) {
      headline = 'Listening…';
      detail = 'The first result arrives a few seconds after recording starts.';
      color = context.mutedText;
      icon = Icons.hearing;
    } else if (activeNow) {
      headline = 'Bowel sound detected';
      detail = recording ? 'In the latest second of sound.' : 'In the last analysed second.';
      color = kEventColor;
      icon = Icons.graphic_eq;
    } else {
      headline = 'Quiet';
      detail = recording ? 'No bowel sound in the latest second.' : 'Recording stopped.';
      color = kQuietColor;
      icon = Icons.waves;
    }

    final perMin = session.perMinute;

    return Container(
      padding: EdgeInsets.fromLTRB(16, 12, 8, 14),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: activeNow ? color : context.borderColor, width: activeNow ? 1.5 : 1),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Title row
          Row(
            children: [
              Text('GUT ACTIVITY',
                  style: TextStyle(
                      color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
              Spacer(),
              IconButton(
                icon: Icon(Icons.info_outline, color: context.faintText, size: 20),
                tooltip: 'What does this show?',
                onPressed: () => _showInfo(context),
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),

          // Big status
          Row(
            children: [
              Icon(icon, color: color, size: 30),
              SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(headline,
                        style: TextStyle(color: color, fontSize: 22, fontWeight: FontWeight.w700)),
                    SizedBox(height: 2),
                    Text(detail, style: TextStyle(color: context.mutedText, fontSize: 13)),
                  ],
                ),
              ),
            ],
          ),
          SizedBox(height: 14),

          // Session numbers
          Padding(
            padding: EdgeInsets.only(right: 8),
            child: Row(
              children: [
                _StatTile(
                  label: 'Events',
                  value: last == null ? '—' : '${session.events}',
                  hint: 'this recording',
                ),
                SizedBox(width: 8),
                _StatTile(
                  label: 'Per minute',
                  value: perMin == null ? '—' : perMin.toStringAsFixed(perMin < 10 ? 1 : 0),
                  hint: perMin == null
                      ? (last == null ? 'no data yet' : 'needs 10 s of sound')
                      : 'of ${session.analysedSeconds.round()} s analysed',
                ),
                SizedBox(width: 8),
                _StatTile(
                  label: 'Last heard',
                  value: _ago(session.lastEventAt),
                  hint: session.lastEventAt == null ? 'none yet' : 'bowel sound',
                ),
              ],
            ),
          ),
          SizedBox(height: 14),

          // Timeline
          Padding(
            padding: EdgeInsets.only(right: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SizedBox(
                  height: 56,
                  width: double.infinity,
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(6),
                    child: CustomPaint(painter: _ProbStripPainter(history, labels)),
                  ),
                ),
                SizedBox(height: 6),
                Row(
                  children: [
                    const _LegendDot(color: kEventColor, text: 'Bowel sound'),
                    SizedBox(width: 12),
                    const _LegendDot(color: kQuietColor, text: 'Background'),
                    Spacer(),
                    Text(
                      last == null ? 'Last 10 s analysed' : 'Updated ${_ago(session.lastResultAt)}',
                      style: TextStyle(color: context.faintText, fontSize: 11),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _StatTile extends StatelessWidget {
  final String label;
  final String value;
  final String hint;

  const _StatTile({required this.label, required this.value, required this.hint});

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Container(
        padding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        decoration: BoxDecoration(
          color: context.colors.surfaceContainerLowest,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: TextStyle(color: context.mutedText, fontSize: 11)),
            SizedBox(height: 2),
            Text(value,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                    color: context.textColor,
                    fontSize: 20,
                    fontWeight: FontWeight.w600,
                    fontFeatures: [FontFeature.tabularFigures()])),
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

class _LegendDot extends StatelessWidget {
  final Color color;
  final String text;

  const _LegendDot({required this.color, required this.text});

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(width: 10, height: 10, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
        SizedBox(width: 5),
        Text(text, style: TextStyle(color: context.mutedText, fontSize: 11)),
      ],
    );
  }
}

class _ProbStripPainter extends CustomPainter {
  final List<DetectionResult> history;
  final List<List<bool>> labels; // post-processed, one list per window
  static const int maxWindows = 10;

  _ProbStripPainter(this.history, this.labels);

  @override
  void paint(Canvas canvas, Size size) {
    // Transparent background: the card behind shows through (light or dark).

    final first = history.length > maxWindows ? history.length - maxWindows : 0;
    final windows = history.sublist(first);
    final windowLabels = labels.sublist(first);
    if (windows.isEmpty) return;

    final total = windows.fold<int>(0, (s, w) => s + w.probs.length);
    final slots = total < maxWindows * 100 ? maxWindows * 100 : total;
    final barW = size.width / slots;
    double x = size.width - total * barW; // right-align newest

    final bar = Paint();
    for (var wi = 0; wi < windows.length; wi++) {
      final w = windows[wi];
      final lab = windowLabels[wi];
      for (var f = 0; f < w.probs.length; f++) {
        final v = w.probs[f] / 255.0;
        final isEvent = f < lab.length && lab[f];
        // Events in orange, everything else muted teal.
        bar.color = isEvent ? kEventColor : kQuietColor.withOpacity(0.55);
        final h = size.height * v;
        canvas.drawRect(Rect.fromLTWH(x, size.height - h, barW + 0.3, h), bar);
        if (isEvent) {
          canvas.drawRect(Rect.fromLTWH(x, 0, barW + 0.3, 3), Paint()..color = kEventColor);
        }
        x += barW;
      }
      // Window separator
      canvas.drawLine(Offset(x, 0), Offset(x, size.height),
          Paint()..color = const Color(0x40808080)..strokeWidth = 1);
    }

    // Threshold line (post-processing high threshold)
    final t = kTunedPostProcess.frame;
    final y = size.height * (1 - t);
    canvas.drawLine(Offset(0, y), Offset(size.width, y),
        Paint()..color = const Color(0x99808080)..strokeWidth = 1);
  }

  @override
  bool shouldRepaint(_ProbStripPainter old) => true;
}