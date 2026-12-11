import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

import '../ble_audio_manager.dart';
import '../widgets/device_card.dart';
import '../theme.dart';

/// Device tab: connect to the wearable, see what it is doing, and check
/// the Bluetooth link. Recording is on the Recordings tab, live audio on
/// the Live sound tab.
class DeviceTab extends StatelessWidget {
  final BleAudioManager manager;
  final bool connected;
  final bool connecting;
  final bool scanning;
  final bool scannedNothing;
  final String? errorText;
  final List<BluetoothDevice> devices;
  final VoidCallback onScan;
  final ValueChanged<BluetoothDevice> onConnect;
  final VoidCallback onDisconnect;
  final VoidCallback onOpenActivity;

  /// "This recording" card (position, meal, feelings) from the study.
  final Widget? studyCard;

  const DeviceTab({
    super.key,
    required this.manager,
    required this.connected,
    required this.connecting,
    required this.scanning,
    required this.scannedNothing,
    required this.errorText,
    required this.devices,
    required this.onScan,
    required this.onConnect,
    required this.onDisconnect,
    required this.onOpenActivity,
    this.studyCard,
  });

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        DeviceCard(
          connected: connected,
          connecting: connecting,
          scanning: scanning,
          scannedNothing: scannedNothing,
          errorText: errorText,
          recording: manager.isRecording,
          streaming: manager.isStreaming,
          deviceName: manager.deviceName,
          devices: devices,
          onScan: onScan,
          onConnect: onConnect,
          onDisconnect: onDisconnect,
        ),
        SizedBox(height: 12),
        if (studyCard != null) ...[
          studyCard!,
          SizedBox(height: 12),
        ],
        if (!connected)
          const _HowToCard()
        else ...[
          if (manager.isRecording) ...[
            _ActivityShortcut(onTap: onOpenActivity),
            SizedBox(height: 12),
          ],
          _LinkCard(manager: manager),
        ],
      ],
    );
  }
}

/// Three steps for a first-time user, shown while nothing is connected.
class _HowToCard extends StatelessWidget {
  const _HowToCard();

  @override
  Widget build(BuildContext context) {
    const steps = [
      'Switch the device on and keep it near the phone.',
      'Tap Find device, then tap your device in the list.',
      'Record on the Recordings tab, or listen on the Live sound tab.',
    ];
    return _Card(
      title: 'HOW TO START',
      child: Column(
        children: [
          for (var i = 0; i < steps.length; i++)
            Padding(
              padding: EdgeInsets.symmetric(vertical: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  CircleAvatar(
                    radius: 11,
                    backgroundColor: context.colors.primary,
                    child: Text('${i + 1}',
                        style: TextStyle(color: context.colors.onPrimary, fontSize: 12)),
                  ),
                  SizedBox(width: 10),
                  Expanded(
                    child: Padding(
                      padding: EdgeInsets.only(top: 2),
                      child: Text(steps[i],
                          style: TextStyle(color: context.mutedText, fontSize: 13)),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

/// While recording: a tap-through to the Activity tab.
class _ActivityShortcut extends StatelessWidget {
  final VoidCallback onTap;

  const _ActivityShortcut({required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Material(
      color: context.cardColor,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(14),
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: 16, vertical: 14),
          child: Row(
            children: [
              Icon(Icons.graphic_eq, color: context.warnColor),
              SizedBox(width: 12),
              Expanded(
                child: Text('See bowel-sound activity',
                    style: TextStyle(color: context.textColor, fontSize: 15, fontWeight: FontWeight.w500)),
              ),
              Icon(Icons.chevron_right, color: context.faintText),
            ],
          ),
        ),
      ),
    );
  }
}

/// Stream format and how much audio was lost over Bluetooth.
class _LinkCard extends StatelessWidget {
  final BleAudioManager manager;

  const _LinkCard({required this.manager});

  @override
  Widget build(BuildContext context) {
    final rate = manager.sampleRate;
    final lostMs = rate > 0 ? (manager.framesLost * 1000) ~/ rate : 0;
    final deviceDropped = manager.deviceFramesDropped;
    final deviceDroppedMs =
        (deviceDropped != null && rate > 0) ? (deviceDropped * 1000) ~/ rate : null;
    final active = manager.isLive && manager.packetsReceived > 0;

    return _Card(
      title: 'BLUETOOTH LINK',
      child: !active
          ? Text('Link details appear while live audio is on.',
              style: TextStyle(color: context.faintText, fontSize: 12))
          : Column(
              children: [
                _row(context, 'Format', manager.formatLabel),
                if (manager.codec == kCodecLac)
                  _row(context, 'Data sent', '${(manager.compressionRatio * 100).round()}% of uncompressed'),
                _row(context, 'Packets received', '${manager.packetsReceived}'),
                _row(
                  context, 'Audio lost',
                  lostMs == 0 ? 'none' : '$lostMs ms',
                  valueColor: lostMs == 0 ? context.okColor : context.warnColor,
                ),
                // From the device: audio it couldn't send because the link
                // was behind. If this accounts for most of "Audio lost", the
                // link is too slow; if not, audio is lost after leaving it.
                if (deviceDroppedMs != null)
                  _row(
                    context, 'Dropped on device',
                    deviceDroppedMs == 0 ? 'none' : '$deviceDroppedMs ms',
                    valueColor:
                        deviceDroppedMs == 0 ? context.okColor : context.warnColor,
                  ),
              ],
            ),
    );
  }

  Widget _row(BuildContext context, String label, String value, {Color? valueColor}) {
    return Padding(
      padding: EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          Expanded(child: Text(label, style: TextStyle(color: context.mutedText, fontSize: 13))),
          Text(value,
              style: TextStyle(
                  color: valueColor ?? context.textColor,
                  fontSize: 13,
                  fontFeatures: [FontFeature.tabularFigures()])),
        ],
      ),
    );
  }
}

/// Dark rounded card with a small caps title, used on this tab.
class _Card extends StatelessWidget {
  final String title;
  final Widget child;

  const _Card({required this.title, required this.child});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: EdgeInsets.fromLTRB(16, 12, 16, 14),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: context.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title,
              style: TextStyle(
                  color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
          SizedBox(height: 8),
          child,
        ],
      ),
    );
  }
}
