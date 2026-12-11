import 'package:flutter/material.dart';

import 'study/study_models.dart';
import 'study/study_service.dart';
import 'study/study_tab.dart';
import 'theme.dart';

/// Windows / desktop version: the study dashboard only.
///
/// A PC has no Bluetooth link to the device in this app, so recording is
/// done on the phone. On the PC the supervisor sees every session and
/// participant, edits the study settings and exports CSV files; a
/// participant sees their own recording log.
class DesktopHome extends StatelessWidget {
  final Membership membership;

  const DesktopHome({super.key, required this.membership});

  @override
  Widget build(BuildContext context) {
    final user = StudyService.instance.user;
    return Scaffold(
      appBar: AppBar(
        title: Row(
          children: [
            Icon(Icons.graphic_eq, color: context.okColor),
            SizedBox(width: 10),
            Text('OpenGUT  ·  ${membership.org.name}'),
          ],
        ),
        actions: [
          Center(
            child: Text(
              '${user?.email ?? ''}  ·  ${membership.isManager ? 'Supervisor' : membership.member.participantId}',
              style: TextStyle(color: context.mutedText, fontSize: 13),
            ),
          ),
          SizedBox(width: 8),
          IconButton(
            tooltip: 'Sign out',
            icon: Icon(Icons.logout),
            onPressed: () => StudyService.instance.signOut(),
          ),
          SizedBox(width: 8),
        ],
      ),
      // Keep lines readable on a wide monitor.
      body: Center(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: 1000),
          child: StudyTab(membership: membership),
        ),
      ),
    );
  }
}
