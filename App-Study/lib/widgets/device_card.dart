import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import '../theme.dart';

/// Device card: what to do next, in plain words.
///   not connected -> "Find device" button and the devices found
///   connected     -> device name, recording / live / idle, disconnect
class DeviceCard extends StatelessWidget {
  final bool connected;
  final bool connecting;
  final bool scanning;
  final bool scannedNothing;
  final String? errorText;
  final bool recording;
  final bool streaming;
  final String? deviceName;
  final List<BluetoothDevice> devices;
  final VoidCallback onScan;
  final ValueChanged<BluetoothDevice> onConnect;
  final VoidCallback onDisconnect;

  const DeviceCard({
    super.key,
    required this.connected,
    required this.connecting,
    required this.scanning,
    required this.scannedNothing,
    required this.errorText,
    required this.recording,
    this.streaming = false,
    required this.deviceName,
    required this.devices,
    required this.onScan,
    required this.onConnect,
    required this.onDisconnect,
  });

  @override
  Widget build(BuildContext context) {
    final Color accent = !connected
        ? context.faintText
        : (recording
            ? context.recordColor
            : (streaming ? context.liveColor : context.okColor));

    return Container(
      padding: EdgeInsets.fromLTRB(16, 12, 12, 12),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: connected ? accent.withOpacity(0.6) : context.borderColor),
      ),
      child: connected ? _connectedView(context, accent) : _disconnectedView(context),
    );
  }

  Widget _connectedView(BuildContext context, Color accent) {
    return Row(
      children: [
        Container(
          width: 44,
          height: 44,
          decoration: BoxDecoration(color: accent.withOpacity(0.15), shape: BoxShape.circle),
          child: Icon(
              recording
                  ? Icons.fiber_manual_record
                  : (streaming ? Icons.graphic_eq : Icons.bluetooth_connected),
              color: accent,
              size: 22),
        ),
        SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(deviceName ?? 'OpenGUT device',
                  style: TextStyle(color: context.textColor, fontSize: 16, fontWeight: FontWeight.w600)),
              SizedBox(height: 2),
              Text(
                recording && streaming
                    ? 'Recording · live audio on'
                    : recording
                        ? 'Recording to SD card'
                        : (streaming ? 'Live audio' : 'Connected · idle'),
                style: TextStyle(color: accent, fontSize: 13, fontWeight: FontWeight.w500),
              ),
            ],
          ),
        ),
        TextButton(
          onPressed: onDisconnect,
          style: TextButton.styleFrom(foregroundColor: context.mutedText),
          child: Text('Disconnect'),
        ),
      ],
    );
  }

  Widget _disconnectedView(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Icon(Icons.bluetooth_searching, color: context.mutedText, size: 22),
            SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('No device connected',
                      style: TextStyle(color: context.textColor, fontSize: 16, fontWeight: FontWeight.w600)),
                  SizedBox(height: 2),
                  Text(
                    connecting
                        ? 'Connecting…'
                        : (scanning ? 'Looking for devices…' : 'Switch the device on, then tap Find device.'),
                    style: TextStyle(color: context.mutedText, fontSize: 12),
                  ),
                ],
              ),
            ),
          ],
        ),
        SizedBox(height: 12),
        SizedBox(
          width: double.infinity,
          child: ElevatedButton.icon(
            onPressed: (scanning || connecting) ? null : onScan,
            icon: scanning
                ? SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                : Icon(Icons.search),
            label: Text(scanning ? 'Searching…' : 'Find device'),
            style: ElevatedButton.styleFrom(
              backgroundColor: context.colors.primary,
              foregroundColor: context.colors.onPrimary,
              padding: EdgeInsets.symmetric(vertical: 12),
            ),
          ),
        ),
        if (errorText != null) ...[
          SizedBox(height: 8),
          Text(errorText!, style: TextStyle(color: context.recordColor, fontSize: 12)),
        ],
        if (devices.isNotEmpty) ...[
          SizedBox(height: 10),
          Text('Tap your device to connect',
              style: TextStyle(color: context.mutedText, fontSize: 12)),
          SizedBox(height: 4),
          for (final d in devices)
            ListTile(
              contentPadding: EdgeInsets.zero,
              dense: true,
              leading: Icon(Icons.sensors, color: context.liveColor),
              title: Text(d.platformName.isEmpty ? 'Unknown device' : d.platformName,
                  style: TextStyle(color: context.textColor)),
              subtitle: Text(d.remoteId.toString(),
                  style: TextStyle(color: context.faintText, fontSize: 11)),
              trailing: connecting
                  ? SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : Icon(Icons.chevron_right, color: context.faintText),
              onTap: connecting ? null : () => onConnect(d),
            ),
        ] else if (scannedNothing && !scanning) ...[
          SizedBox(height: 8),
          Text('No device found. Is it switched on and close to the phone?',
              style: TextStyle(color: context.warnColor, fontSize: 12)),
        ],
      ],
    );
  }
}
