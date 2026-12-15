import 'package:flutter/material.dart';

import 'study_format.dart';
import 'study_models.dart';
import 'study_service.dart';
import 'study_widgets.dart';
import 'supervisor_view.dart';
import 'study_theme.dart';

/// Study tab: participants see their own recording log; the owner and
/// admins see the supervisor dashboard.
class StudyTab extends StatelessWidget {
  final Membership membership;

  const StudyTab({super.key, required this.membership});

  @override
  Widget build(BuildContext context) {
    return membership.isManager
        ? SupervisorView(membership: membership)
        : _ParticipantView(membership: membership);
  }
}

class _ParticipantView extends StatelessWidget {
  final Membership membership;

  const _ParticipantView({required this.membership});

  Future<void> _leave(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (d) => AlertDialog(
        title: Text('Leave this study?'),
        content: Text(
            'Your recordings stay with the researchers. You can join again later with the study code.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d, false), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(d, true), child: Text('Leave')),
        ],
      ),
    );
    if (ok == true) await StudyService.instance.leaveOrganization();
  }

  @override
  Widget build(BuildContext context) {
    final user = StudyService.instance.user;

    return StreamBuilder<List<SessionLog>>(
      stream: StudyService.instance.mySessions(membership),
      builder: (context, snap) {
        final sessions = snap.data ?? <SessionLog>[];
        final weekAgo = DateTime.now().subtract(Duration(days: 7));
        final thisWeek = sessions.where((s) => (s.startedAt ?? DateTime(0)).isAfter(weekAgo)).length;

        return ListView(
          padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
          children: [
            Container(
              padding: EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: context.cardColor,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: context.borderColor),
              ),
              child: Row(
                children: [
                  CircleAvatar(
                    radius: 22,
                    backgroundColor: context.colors.primary,
                    child: Icon(Icons.science_outlined, color: context.colors.onPrimary),
                  ),
                  SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(membership.org.name,
                            style: TextStyle(
                                color: context.textColor, fontSize: 16, fontWeight: FontWeight.w600)),
                        SizedBox(height: 2),
                        Text('Participant ${membership.member.participantId}',
                            style: TextStyle(color: context.mutedText, fontSize: 13)),
                        Text(user?.email ?? '',
                            style: TextStyle(color: context.faintText, fontSize: 12)),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            SizedBox(height: 12),
            Row(
              children: [
                StatBox('Recordings', '${sessions.length}'),
                SizedBox(width: 8),
                StatBox('Total time', fmtHours(totalTime(sessions))),
                SizedBox(width: 8),
                StatBox('This week', '$thisWeek'),
              ],
            ),
            SectionTitle('MY RECORDINGS'),
            if (snap.connectionState == ConnectionState.waiting && sessions.isEmpty)
              Padding(
                padding: EdgeInsets.all(24),
                child: Center(child: CircularProgressIndicator()),
              )
            else if (sessions.isEmpty)
              Padding(
                padding: EdgeInsets.symmetric(vertical: 24),
                child: Text(
                  'No recordings yet. Connect the device, fill in "This recording" '
                  'on the Device tab, then tap Record.',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: context.mutedText),
                ),
              )
            else
              ...sessionsByDay(
            context,
                sessions,
                (s) => SessionTile(session: s, onTap: () => showSessionDetails(context, s)),
              ),
            SizedBox(height: 24),
            OutlinedButton.icon(
              onPressed: () => StudyService.instance.signOut(),
              icon: Icon(Icons.logout),
              label: Text('Sign out'),
            ),
            TextButton(
              onPressed: () => _leave(context),
              child: Text('Leave this study', style: TextStyle(color: context.faintText)),
            ),
          ],
        );
      },
    );
  }
}
