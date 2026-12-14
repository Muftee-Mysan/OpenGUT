import 'package:flutter/material.dart';

import 'study_format.dart';
import 'study_models.dart';
import '../theme.dart';

/// Shared pieces for the Study tab.


class SectionTitle extends StatelessWidget {
  final String text;
  final Widget? trailing;

  const SectionTitle(this.text, {super.key, this.trailing});

  @override
  Widget build(BuildContext context) => Padding(
        padding: EdgeInsets.fromLTRB(4, 16, 4, 8),
        child: Row(
          children: [
            Text(text,
                style: TextStyle(
                    color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
            Spacer(),
            if (trailing != null) trailing!,
          ],
        ),
      );
}

/// A small number with a label, three to a row.
class StatBox extends StatelessWidget {
  final String label;
  final String value;

  const StatBox(this.label, this.value, {super.key});

  @override
  Widget build(BuildContext context) => Expanded(
        child: Container(
          padding: EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(color: context.cardColor, borderRadius: BorderRadius.circular(12)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(label, style: TextStyle(color: context.mutedText, fontSize: 11)),
              SizedBox(height: 2),
              Text(value,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(color: context.textColor, fontSize: 20, fontWeight: FontWeight.w600)),
            ],
          ),
        ),
      );
}

/// Total recorded time of finished sessions.
Duration totalTime(Iterable<SessionLog> s) =>
    s.where((x) => x.finished).fold(Duration.zero, (sum, x) => sum + x.duration);

/// One session in a list.
class SessionTile extends StatelessWidget {
  final SessionLog session;
  final String? who; // participant ID, shown to supervisors
  final VoidCallback? onTap;

  const SessionTile({super.key, required this.session, this.who, this.onTap});

  @override
  Widget build(BuildContext context) {
    final s = session;
    final start = s.startedAt;
    final context_ = [
      if (s.posture != null) s.posture!,
      if (s.meal != null) s.meal!,
      if (s.moods.isNotEmpty) s.moods.join(', '),
    ].join('  ·  ');

    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: EdgeInsets.symmetric(horizontal: 4, vertical: 10),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(
                color: (s.finished ? context.colors.primary : context.recordColor).withOpacity(0.18),
                shape: BoxShape.circle,
              ),
              child: Icon(s.finished ? Icons.graphic_eq : Icons.fiber_manual_record,
                  size: 18, color: s.finished ? context.liveColor : context.recordColor),
            ),
            SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      if (who != null) ...[
                        Text(who!,
                            style: TextStyle(
                                color: context.textColor, fontSize: 14, fontWeight: FontWeight.w600)),
                        Text('  ·  ', style: TextStyle(color: context.faintText)),
                      ],
                      Expanded(
                        child: Text(
                          start == null ? '—' : '${dayLabel(start)} ${fmtTime(start)}',
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                              color: who == null ? context.textColor : context.mutedText,
                              fontSize: 14,
                              fontWeight: who == null ? FontWeight.w600 : FontWeight.normal),
                        ),
                      ),
                      Text(
                        s.finished ? fmtDuration(s.duration) : 'in progress',
                        style: TextStyle(
                            color: s.finished ? context.mutedText : context.recordColor, fontSize: 13),
                      ),
                    ],
                  ),
                  SizedBox(height: 2),
                  Text(context_.isEmpty ? 'No details selected' : context_,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(color: context.mutedText, fontSize: 12)),
                  if (s.changes.isNotEmpty)
                    Text(
                      '${s.changes.length} update${s.changes.length == 1 ? '' : 's'} during the recording',
                      style: TextStyle(color: context.faintText, fontSize: 12),
                    ),
                  if (s.events != null)
                    Text(
                      '${s.events} bowel-sound events'
                      '${s.eventsPerMin != null ? ' · ${s.eventsPerMin!.toStringAsFixed(1)}/min' : ''}',
                      style: TextStyle(color: context.warnColor, fontSize: 12),
                    ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Full details of one session in a bottom sheet.
Future<void> showSessionDetails(
  BuildContext context,
  SessionLog s, {
  String? who,
  String? name,
  Future<void> Function()? onDelete,
}) {
  Widget row(String label, String value) => Padding(
        padding: EdgeInsets.symmetric(vertical: 5),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
                width: 120,
                child: Text(label, style: TextStyle(color: context.mutedText, fontSize: 13))),
            Expanded(child: Text(value, style: TextStyle(color: context.textColor, fontSize: 13))),
          ],
        ),
      );

  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: context.colors.surfaceContainerLow,
    shape: RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(18))),
    builder: (ctx) => SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(20, 16, 20, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(s.startedAt == null ? 'Recording' : 'Recording, ${dayLabel(s.startedAt!)}',
              style: TextStyle(color: context.textColor, fontSize: 18, fontWeight: FontWeight.w700)),
          SizedBox(height: 12),
          if (who != null) row('Participant', who),
          if (name != null && name.isNotEmpty) row('Name', name),
          row('Started', fmtDateTime(s.startedAt)),
          row('Finished', s.finished ? fmtDateTime(s.endedAt) : 'Not finished (still recording, or the app was closed)'),
          row('Duration', s.finished ? fmtDuration(s.duration) : '—'),
          row('Position', s.posture ?? '—'),
          row('Meal', s.meal ?? '—'),
          row('Feelings', s.moods.isEmpty ? '—' : s.moods.join(', ')),
          if (s.notes.isNotEmpty) row('Notes', s.notes),
          ...() {
            final what = describeChanges(s.posture, s.meal, s.moods, s.changes);
            return [
              for (var i = 0; i < s.changes.length; i++)
                row(
                  'At ${fmtOffset(s.changes[i].offsetSec)}',
                  [
                    if (what[i].isNotEmpty) what[i],
                    if (s.changes[i].comment.isNotEmpty) '"${s.changes[i].comment}"',
                  ].join('\n'),
                ),
            ];
          }(),
          Divider(color: context.borderColor, height: 24),
          row('Bowel sounds', s.events == null ? '—' : '${s.events} events'),
          row('Rate', s.eventsPerMin == null ? '—' : '${s.eventsPerMin!.toStringAsFixed(2)} per min'),
          row('Analysed', s.analysedSec == null ? '—' : '${s.analysedSec} s of sound'),
          row('Audio lost', s.audioLostMs == null ? '—' : '${s.audioLostMs} ms'),
          row('Device', s.deviceName ?? '—'),
          row('SD card file', s.phoneFile ?? '—'),
          if (onDelete != null) ...[
            SizedBox(height: 16),
            TextButton.icon(
              onPressed: () async {
                final ok = await showDialog<bool>(
                  context: ctx,
                  builder: (d) => AlertDialog(
                    title: Text('Delete this session log?'),
                    content: Text('The log is removed for everyone. Audio files are not affected.'),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(d, false), child: Text('Cancel')),
                      TextButton(onPressed: () => Navigator.pop(d, true), child: Text('Delete')),
                    ],
                  ),
                );
                if (ok == true) {
                  await onDelete();
                  if (ctx.mounted) Navigator.pop(ctx);
                }
              },
              icon: Icon(Icons.delete_outline, color: context.recordColor),
              label: Text('Delete session log', style: TextStyle(color: context.recordColor)),
            ),
          ],
        ],
      ),
    ),
  );
}

/// Sessions with a heading per day.
List<Widget> sessionsByDay(
  BuildContext context,
  List<SessionLog> sessions,
  Widget Function(SessionLog s) tile,
) {
  final out = <Widget>[];
  String? day;
  for (final s in sessions) {
    final d = s.startedAt == null ? 'Unknown date' : dayLabel(s.startedAt!);
    if (d != day) {
      day = d;
      out.add(Padding(
        padding: EdgeInsets.fromLTRB(4, 14, 4, 2),
        child: Text(d, style: TextStyle(color: context.mutedText, fontSize: 13, fontWeight: FontWeight.w600)),
      ));
    }
    out.add(tile(s));
    out.add(Divider(color: context.borderColor, height: 1));
  }
  return out;
}
