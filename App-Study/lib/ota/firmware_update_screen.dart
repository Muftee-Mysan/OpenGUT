import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import 'firmware_release.dart';
import 'firmware_updater.dart';
import '../theme.dart';


/// Checks Firestore for a release newer than the connected device's
/// firmware. Returns null if there is none, it doesn't fit this board, or
/// the check fails (offline etc.) -- this is only a hint, never an error.
Future<FirmwareRelease?> findFirmwareUpdate(BleAudioManager manager) async {
  if (!FirmwareUpdater.supported || !manager.isConnected) return null;
  try {
    final release = await FirmwareRelease.fetchLatest();
    if (release == null) return null;
    final device = FwVersion.tryParse(manager.firmwareVersion);
    if (!release.isNewerThan(device) || !release.fitsBoard(manager.boardName)) return null;
    return release;
  } catch (_) {
    return null;
  }
}

/// Device firmware page: current version, latest release, and the update
/// itself with progress. Can't be left while an update is running.
class FirmwareUpdateScreen extends StatefulWidget {
  final BleAudioManager manager;

  const FirmwareUpdateScreen({super.key, required this.manager});

  @override
  State<FirmwareUpdateScreen> createState() => _FirmwareUpdateScreenState();
}

class _FirmwareUpdateScreenState extends State<FirmwareUpdateScreen> {
  late final FirmwareUpdater _updater = FirmwareUpdater(widget.manager);

  FirmwareRelease? _release;
  bool _loading = true;
  String? _loadError;

  @override
  void initState() {
    super.initState();
    _updater.addListener(_changed);
    _load();
  }

  @override
  void dispose() {
    _updater.removeListener(_changed);
    _updater.dispose();
    super.dispose();
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final r = await FirmwareRelease.fetchLatest();
      if (!mounted) return;
      setState(() => _release = r);
    } catch (e) {
      if (mounted) setState(() => _loadError = 'Could not check for updates: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _confirmAndRun(FirmwareRelease release) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Install firmware ${release.version}?'),
        content: Text(
          'This takes about a minute. Keep the phone close to the device and '
          'keep this screen open.\n\n'
          'The device restarts at the end. If the new firmware does not start '
          'correctly, the device goes back to its current firmware.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text('Install')),
        ],
      ),
    );
    if (ok == true) await _updater.run(release);
  }

  @override
  Widget build(BuildContext context) {
    final m = widget.manager;
    final deviceVersion = FwVersion.tryParse(m.firmwareVersion);
    final release = _release;
    final running = _updater.running;

    return PopScope(
      canPop: !running,
      child: Scaffold(
        appBar: AppBar(
          title: Text('Device firmware'),
          automaticallyImplyLeading: !running,
        ),
        body: SafeArea(
          child: ListView(
            padding: EdgeInsets.all(16),
            children: [
              _InfoCard(rows: [
                ('Device', m.deviceName ?? (m.isConnected ? 'Connected' : 'Not connected')),
                ('Installed', deviceVersion?.toString() ?? (m.isConnected ? 'Unknown (older firmware)' : '—')),
                if (m.boardName != null) ('Board', m.boardName!),
                ('Latest', _loading ? 'Checking…' : (release?.version.toString() ?? 'None published')),
              ]),
              SizedBox(height: 16),
              if (_loadError != null) _Message(text: _loadError!, color: context.warnColor),
              if (release != null && release.notes.isNotEmpty) ...[
                Text("What's new", style: TextStyle(color: context.mutedText, fontWeight: FontWeight.w600)),
                SizedBox(height: 6),
                Text(release.notes, style: TextStyle(color: context.mutedText, height: 1.4)),
                SizedBox(height: 16),
              ],
              ..._body(release, deviceVersion),
            ],
          ),
        ),
      ),
    );
  }

  List<Widget> _body(FirmwareRelease? release, FwVersion? deviceVersion) {
    final u = _updater;

    if (u.phase != OtaPhase.idle) {
      return [
        if (u.running) ...[
          LinearProgressIndicator(value: u.progress, color: context.okColor, backgroundColor: context.borderColor),
          SizedBox(height: 12),
        ],
        _Message(
          text: u.message,
          color: switch (u.phase) {
            OtaPhase.done => context.okColor,
            OtaPhase.failed => context.recordColor,
            _ => context.mutedText,
          },
        ),
        SizedBox(height: 12),
        if (u.phase == OtaPhase.uploading)
          OutlinedButton(onPressed: u.cancel, child: Text('Cancel update')),
        if (!u.running)
          FilledButton(
            onPressed: () {
              u.reset();
              _load();
            },
            style: FilledButton.styleFrom(backgroundColor: context.colors.primary),
            child: Text('OK'),
          ),
      ];
    }

    if (_loading || release == null) return [];

    if (!release.isNewerThan(deviceVersion)) {
      return [_Message(text: 'The device has the latest firmware.', color: context.okColor)];
    }

    final blocked = u.blockedReason(release);
    return [
      if (release.mandatory)
        _Message(text: 'This update is required for the study.', color: context.warnColor),
      if (blocked != null) _Message(text: blocked, color: context.warnColor),
      SizedBox(height: 8),
      FilledButton.icon(
        onPressed: blocked == null ? () => _confirmAndRun(release) : null,
        icon: Icon(Icons.system_update),
        label: Text('Install ${release.version}'),
        style: FilledButton.styleFrom(backgroundColor: context.colors.primary, foregroundColor: context.colors.onPrimary),
      ),
    ];
  }
}

class _InfoCard extends StatelessWidget {
  final List<(String, String)> rows;

  const _InfoCard({required this.rows});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: EdgeInsets.all(16),
      decoration: BoxDecoration(color: context.cardColor, borderRadius: BorderRadius.circular(12)),
      child: Column(
        children: [
          for (final (label, value) in rows)
            Padding(
              padding: EdgeInsets.symmetric(vertical: 4),
              child: Row(
                children: [
                  SizedBox(width: 90, child: Text(label, style: TextStyle(color: context.mutedText))),
                  Expanded(child: Text(value, style: TextStyle(color: context.textColor))),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _Message extends StatelessWidget {
  final String text;
  final Color color;

  const _Message({required this.text, required this.color});

  @override
  Widget build(BuildContext context) => Padding(
        padding: EdgeInsets.only(bottom: 8),
        child: Text(text, style: TextStyle(color: color, height: 1.4)),
      );
}
