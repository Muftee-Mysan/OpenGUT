import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../detection.dart';
import '../theme.dart';

/// Gut activity tab: the board's bowel-sound detection (status, session
/// numbers and timeline). The card itself is in detection.dart.
class ActivityTab extends StatelessWidget {
  final BleAudioManager manager;
  final bool connected;

  const ActivityTab({super.key, required this.manager, required this.connected});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        DetectionCard(
          history: manager.detectionHistory,
          session: manager.detectionSession,
          recording: manager.isRecording,
          connected: connected,
        ),
        SizedBox(height: 12),
        Padding(
          padding: EdgeInsets.symmetric(horizontal: 4),
          child: Text(
            'Keep the device still on the skin while recording: tapping, rubbing '
            'or talking near the microphone can also be detected as bowel sounds. '
            'Research prototype, not a medical device.',
            style: TextStyle(color: context.faintText, fontSize: 12, height: 1.4),
          ),
        ),
      ],
    );
  }
}
