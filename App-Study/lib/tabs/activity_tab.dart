import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../bs_events.dart';
import '../detection.dart';
import '../theme.dart';

/// Gut activity tab: bowel sounds found on the board from signal features
/// (bs_events.dart), and the older ML model's card for firmware that still
/// has it (detection.dart).
class ActivityTab extends StatelessWidget {
  final BleAudioManager manager;
  final bool connected;

  const ActivityTab({super.key, required this.manager, required this.connected});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        BsEventsCard(manager: manager, connected: connected),
        if (manager.hasModelDetection) ...[
          SizedBox(height: 12),
          DetectionCard(
            history: manager.detectionHistory,
            session: manager.detectionSession,
            recording: manager.isRecording,
            connected: connected,
          ),
        ],
        SizedBox(height: 12),
        Padding(
          padding: EdgeInsets.symmetric(horizontal: 4),
          child: Text(
            'Keep the device still on the skin while listening: tapping, rubbing '
            'or talking near the microphone can still be taken for bowel sounds. '
            'Research prototype, not a medical device.',
            style: TextStyle(color: context.faintText, fontSize: 12, height: 1.4),
          ),
        ),
      ],
    );
  }
}
