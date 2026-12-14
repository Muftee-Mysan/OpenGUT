import 'platform_utils.dart';
import 'study_models.dart';

/// Date, time and duration text (no extra packages needed).
String two(int v) => v.toString().padLeft(2, '0');

String fmtDate(DateTime d) => '${d.year}-${two(d.month)}-${two(d.day)}';

String fmtTime(DateTime d) => '${two(d.hour)}:${two(d.minute)}';

String fmtDateTime(DateTime? d) => d == null ? '—' : '${fmtDate(d)} ${fmtTime(d)}';

/// "1 h 05 min", "12 min", "45 s".
String fmtDuration(Duration d) {
  if (d.inHours > 0) return '${d.inHours} h ${two(d.inMinutes % 60)} min';
  if (d.inMinutes > 0) return '${d.inMinutes} min';
  return '${d.inSeconds} s';
}

/// "3.5 h" for totals.
String fmtHours(Duration d) {
  final h = d.inSeconds / 3600;
  return h >= 10 ? '${h.round()} h' : '${h.toStringAsFixed(1)} h';
}

/// Friendly day label: "Today", "Yesterday" or the date.
String dayLabel(DateTime d) {
  final now = DateTime.now();
  final today = DateTime(now.year, now.month, now.day);
  final day = DateTime(d.year, d.month, d.day);
  final diff = today.difference(day).inDays;
  if (diff == 0) return 'Today';
  if (diff == 1) return 'Yesterday';
  return fmtDate(d);
}

/// Writes [sessions] to a CSV file. Phone: share sheet (Drive, e-mail...).
/// Windows: saved in Downloads and shown in Explorer. Browser: downloaded.
/// Returns a message for the user, or null when the share sheet was shown. [participantIdOf] gives the current ID for
/// a user (the supervisor may have renamed it after the recording);
/// [nameOf] adds a name column when given.
Future<String?> shareSessionsCsv(
  List<SessionLog> sessions, {
  required String orgName,
  required String Function(SessionLog s) participantIdOf,
  String Function(SessionLog s)? nameOf,
}) async {
  String cell(Object? v) {
    final s = v?.toString() ?? '';
    return (s.contains(',') || s.contains('"') || s.contains('\n'))
        ? '"${s.replaceAll('"', '""')}"'
        : s;
  }

  final header = [
    'session_id',
    'participant_id',
    if (nameOf != null) 'name',
    'start',
    'end',
    'duration_min',
    'position',
    'meal',
    'feelings',
    'notes',
    'bowel_sound_events',
    'events_per_min',
    'analysed_sec',
    'audio_lost_ms',
    'device',
    'phone_file',
    'updates',
    'updates_timeline',
  ];

  final rows = <String>[header.join(',')];
  for (final s in sessions) {
    rows.add([
      s.id,
      participantIdOf(s),
      if (nameOf != null) nameOf(s),
      fmtDateTime(s.startedAt),
      s.finished ? fmtDateTime(s.endedAt) : '',
      s.finished ? (s.duration.inSeconds / 60).toStringAsFixed(1) : '',
      s.posture ?? '',
      s.meal ?? '',
      s.moods.join('; '),
      s.notes,
      s.events ?? '',
      s.eventsPerMin?.toStringAsFixed(2) ?? '',
      s.analysedSec ?? '',
      s.audioLostMs ?? '',
      s.deviceName ?? '',
      s.phoneFile ?? '',
      s.changes.length,
      _timelineText(s),
    ].map(cell).join(','));
  }

  final now = DateTime.now();
  final safeOrg = orgName.replaceAll(RegExp(r'[^A-Za-z0-9]+'), '_');
  final fileName = '${safeOrg}_sessions_${fmtDate(now)}_${two(now.hour)}${two(now.minute)}.csv';
  return saveCsv(fileName, rows.join('\n'), '$orgName sessions');
}

/// "2:35 Feelings + Thirsty; 7:48 \"had water\"" for one CSV cell.
String _timelineText(SessionLog s) {
  final what = describeChanges(s.posture, s.meal, s.moods, s.changes);
  return [
    for (var i = 0; i < s.changes.length; i++)
      [
        fmtOffset(s.changes[i].offsetSec),
        if (what[i].isNotEmpty) what[i],
        if (s.changes[i].comment.isNotEmpty) '"${s.changes[i].comment}"',
      ].join(' '),
  ].join('; ');
}

/// One row per moment of each recording: its start, then every update and
/// comment, with the time into the recording and the details from then on.
/// Same saving as [shareSessionsCsv].
Future<String?> shareTimelineCsv(
  List<SessionLog> sessions, {
  required String orgName,
  required String Function(SessionLog s) participantIdOf,
  String Function(SessionLog s)? nameOf,
}) async {
  String cell(Object? v) {
    final s = v?.toString() ?? '';
    return (s.contains(',') || s.contains('"') || s.contains('\n'))
        ? '"${s.replaceAll('"', '""')}"'
        : s;
  }

  final header = [
    'session_id',
    'participant_id',
    if (nameOf != null) 'name',
    'recording_start',
    'time_into_recording',
    'offset_sec',
    'clock_time',
    'kind',
    'position',
    'meal',
    'feelings',
    'change',
    'comment',
    'phone_file',
  ];
  final rows = <String>[header.join(',')];

  for (final s in sessions) {
    final id = participantIdOf(s);
    final name = nameOf?.call(s);
    final what = describeChanges(s.posture, s.meal, s.moods, s.changes);
    String? posture = s.posture, meal = s.meal;
    var moods = s.moods;

    List<Object?> line(int offset, DateTime? at, String kind, String change, String comment) => [
          s.id,
          id,
          if (nameOf != null) name,
          fmtDateTime(s.startedAt),
          fmtOffset(offset),
          offset,
          at == null ? '' : fmtDateTime(at),
          kind,
          posture ?? '',
          meal ?? '',
          moods.join('; '),
          change,
          comment,
          s.phoneFile ?? '',
        ];

    rows.add(line(0, s.startedAt, 'start', '', s.notes).map(cell).join(','));
    for (var i = 0; i < s.changes.length; i++) {
      final c = s.changes[i];
      if (c.details) {
        posture = c.posture;
        meal = c.meal;
        moods = c.moods;
      }
      final at = c.at ?? s.startedAt?.add(Duration(seconds: c.offsetSec));
      rows.add(line(c.offsetSec, at, c.details ? 'update' : 'comment', what[i], c.comment).map(cell).join(','));
    }
  }

  final now = DateTime.now();
  final safeOrg = orgName.replaceAll(RegExp(r'[^A-Za-z0-9]+'), '_');
  final fileName = '${safeOrg}_timeline_${fmtDate(now)}_${two(now.hour)}${two(now.minute)}.csv';
  return saveCsv(fileName, rows.join('\n'), '$orgName recording timeline');
}
