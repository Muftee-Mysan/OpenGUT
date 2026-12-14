import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';

import 'auth_screens.dart';
import 'session_form.dart';
import 'session_tracker.dart';
import 'study_tab.dart';

/// The optional study: sign in, join a study with its code (or start one as
/// a researcher), then see the recording log, or the supervisor dashboard.
/// Opened from the app bar; the rest of the app works without it.
class StudyPage extends StatelessWidget {
  const StudyPage({super.key});

  @override
  Widget build(BuildContext context) {
    if (Firebase.apps.isEmpty) {
      return Scaffold(
        appBar: AppBar(title: const Text('Study')),
        body: const Center(
          child: Padding(
            padding: EdgeInsets.all(24),
            child: Text('The study service could not be started on this phone.', textAlign: TextAlign.center),
          ),
        ),
      );
    }
    return StudyGate(
      builder: (membership) => Scaffold(
        appBar: AppBar(title: Text(membership.isManager ? membership.org.name : 'Study')),
        body: StudyTab(membership: membership),
      ),
    );
  }
}

/// Live tab card: what will be logged with the next recording, and a
/// comment button while one is being logged.
class StudyRecordingCard extends StatelessWidget {
  final SessionTracker tracker;
  final VoidCallback onEdit;

  const StudyRecordingCard({super.key, required this.tracker, required this.onEdit});

  Future<void> _comment(BuildContext context) async {
    final controller = TextEditingController();
    final text = await showDialog<String>(
      context: context,
      builder: (d) => AlertDialog(
        title: const Text('Comment'),
        content: TextField(
          controller: controller,
          autofocus: true,
          textCapitalization: TextCapitalization.sentences,
          decoration: const InputDecoration(hintText: 'e.g. cramps, ate a biscuit'),
          onSubmitted: (v) => Navigator.pop(d, v),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(d, controller.text), child: const Text('Add')),
        ],
      ),
    );
    controller.dispose();
    if (text != null && text.trim().isNotEmpty) {
      tracker.addComment(text);
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Comment added')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: tracker,
      builder: (context, _) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SessionContextCard(tracker: tracker, onEdit: onEdit),
          if (tracker.active)
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: () => _comment(context),
                icon: const Icon(Icons.add_comment_outlined, size: 18),
                label: const Text('Add a comment'),
              ),
            ),
        ],
      ),
    );
  }
}
