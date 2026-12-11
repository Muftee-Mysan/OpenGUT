import 'package:flutter/material.dart';

import 'tabs/recordings_tab.dart';
import 'theme.dart';

/// The recordings list as a page of its own (the app now shows it as the
/// Recordings tab; this is kept for any code that still pushes the page).
class RecordingsScreen extends StatelessWidget {
  const RecordingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text('Saved recordings'),
      ),
      body: RecordingsTab(),
    );
  }
}
