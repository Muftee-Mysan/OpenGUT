
import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'firmware.dart';
import 'opengut_ble.dart';

/// The connected board and its latest status, kept current by the home page
/// (the connection object changes when the board restarts after an update).
class BoardLink {
  final OpenGutConnection? connection;
  final OpenGutStatus? status;
  const BoardLink(this.connection, this.status);
}

class FirmwarePage extends StatefulWidget {
  final ValueNotifier<BoardLink> link;
  final FirmwareUpdater updater;

  const FirmwarePage({super.key, required this.link, required this.updater});

  @override
  State<FirmwarePage> createState() => _FirmwarePageState();
}

class _FirmwarePageState extends State<FirmwarePage> {
  FirmwareRelease? _release;
  String? _releaseError;
  bool _checking = false;
  McubootImage? _picked; // a .bin from the phone
  String? _pickedName;
  bool _preparing = false;

  @override
  void initState() {
    super.initState();
    _checkRelease();
  }

  OpenGutConnection? get _connection => widget.link.value.connection;

  Future<void> _checkRelease() async {
    setState(() {
      _checking = true;
      _releaseError = null;
    });
    try {
      final release = await FirmwareRelease.fetchLatest(board: _connection?.boardModel);
      if (mounted) setState(() => _release = release);
    } catch (e) {
      if (mounted) setState(() => _releaseError = 'Could not check GitHub: $e');
    } finally {
      if (mounted) setState(() => _checking = false);
    }
  }

  Future<void> _pickFile() async {
    final picked = await FilePicker.pickFile(type: FileType.any);
    if (picked == null) return;
    try {
      final image = McubootImage.parse(await picked.readAsBytes());
      setState(() {
        _picked = image;
        _pickedName = picked.name;
      });
    } catch (e) {
      _snack('$e');
    }
  }

  Future<void> _install(Future<McubootImage> Function() getImage) async {
    final connection = _connection;
    if (connection == null) return;
    setState(() => _preparing = true);
    try {
      final image = await getImage();
      final blocked = FirmwareUpdater.blockedReason(connection, widget.link.value.status, image);
      if (blocked != null) {
        _snack(blocked);
        return;
      }
      if (!mounted) return;
      final current = FwVersion.tryParse(connection.firmwareVersion);
      final ok = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text('Install ${image.version}?'),
          content: Text(
            'The board now runs ${current ?? 'an unknown version'}.'
            '${current != null && !(image.version > current) ? '\n\nThis is not newer than the installed firmware.' : ''}'
            '\n\nThe upload takes about a minute. Then the board restarts and swaps the '
            'firmware (about 30 s, LEDs off): keep it powered and close by. Recordings, '
            'settings and the IMU calibration are kept. If the new firmware does not '
            'start, the board goes back to the current one by itself.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Not now')),
            FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Install')),
          ],
        ),
      );
      if (ok == true) await widget.updater.start(connection, image);
    } catch (e) {
      _snack('$e');
    } finally {
      if (mounted) setState(() => _preparing = false);
    }
  }

  void _snack(String text) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Board firmware')),
      body: ListenableBuilder(
        listenable: Listenable.merge([widget.updater, widget.link]),
        builder: (context, _) => _body(context),
      ),
    );
  }

  Widget _body(BuildContext context) {
    final theme = Theme.of(context);
    final connection = _connection;
    final updater = widget.updater;
    final current = FwVersion.tryParse(connection?.firmwareVersion);
    final release = _release;
    final releaseVersion = release?.version;
    final busy = updater.running || _preparing;

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Card(
          child: ListTile(
            leading: const Icon(Icons.memory),
            title: Text(connection == null
                ? 'Not connected'
                : current != null
                    ? 'Firmware $current'
                    : 'Firmware before 2.0.0'),
            subtitle: Text(connection == null
                ? 'Waiting for the board…'
                : '${connection.device.platformName}'
                    '${connection.boardModel != null ? '  ·  ${connection.boardModel}' : ''}'),
          ),
        ),
        if (connection != null && !connection.hasSmp)
          Card(
            color: theme.colorScheme.tertiaryContainer,
            child: const ListTile(
              leading: Icon(Icons.usb),
              title: Text('Update with the DK once'),
              subtitle: Text('This firmware has no bootloader for Bluetooth updates. Flash the '
                  '2.0.0 (or later) .hex with the nRF52840 DK once; after that, updates '
                  'work from here. See Firmware/README.md.'),
            ),
          ),
        if (updater.phase != OtaPhase.idle) _progressCard(theme, updater),
        const SizedBox(height: 8),
        Text('Latest release', style: theme.textTheme.titleMedium),
        const SizedBox(height: 4),
        if (_checking)
          const ListTile(leading: CircularProgressIndicator(), title: Text('Checking GitHub…'))
        else if (_releaseError != null)
          ListTile(
            leading: const Icon(Icons.cloud_off),
            title: Text(_releaseError!),
            trailing: IconButton(onPressed: _checkRelease, icon: const Icon(Icons.refresh)),
          )
        else if (release == null)
          ListTile(
            leading: const Icon(Icons.info_outline),
            title: const Text('The latest release has no Bluetooth update for this board.'),
            trailing: IconButton(onPressed: _checkRelease, icon: const Icon(Icons.refresh)),
          )
        else
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text('${release.tag}  ·  ${(release.size / 1024).toStringAsFixed(0)} KB',
                      style: theme.textTheme.titleSmall),
                  Text(
                    current == null || releaseVersion == null
                        ? release.assetName
                        : releaseVersion > current
                            ? 'Newer than the board\'s $current'
                            : 'The board is up to date',
                    style: theme.textTheme.bodySmall,
                  ),
                  if (release.notes.trim().isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Text(release.notes.trim(), maxLines: 8, overflow: TextOverflow.ellipsis),
                  ],
                  const SizedBox(height: 8),
                  if (kIsWeb)
                    // GitHub's release files send no CORS header, so the page
                    // cannot fetch them: the user downloads the file instead.
                    SelectableText(
                      'In a browser: download ${release.assetName} from '
                      '${FirmwareRelease.releasesPage}, then install it with Choose file below.',
                      style: theme.textTheme.bodySmall,
                    )
                  else
                    FilledButton.icon(
                      onPressed: (connection == null || busy) ? null : () => _install(release.download),
                      icon: const Icon(Icons.system_update),
                      label: Text('Install ${release.tag}'),
                    ),
                ],
              ),
            ),
          ),
        const SizedBox(height: 16),
        Text('From a file', style: theme.textTheme.titleMedium),
        const SizedBox(height: 4),
        Text('A signed "…-update.bin" (or zephyr.signed.bin from your own build). The board '
            'only accepts images signed with its own key.',
            style: theme.textTheme.bodySmall),
        const SizedBox(height: 8),
        Row(
          children: [
            OutlinedButton.icon(
              onPressed: busy ? null : _pickFile,
              icon: const Icon(Icons.folder_open),
              label: const Text('Choose file'),
            ),
            const SizedBox(width: 8),
            if (_picked != null)
              Expanded(
                child: FilledButton.tonal(
                  onPressed: (connection == null || busy) ? null : () => _install(() async => _picked!),
                  child: Text('Install ${_picked!.version}', overflow: TextOverflow.ellipsis),
                ),
              ),
          ],
        ),
        if (_picked != null)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('$_pickedName  ·  ${_picked!.sizeLabel}', style: theme.textTheme.bodySmall),
          ),
      ],
    );
  }

  Widget _progressCard(ThemeData theme, FirmwareUpdater updater) {
    final (icon, color) = switch (updater.phase) {
      OtaPhase.done => (Icons.check_circle, theme.colorScheme.primary),
      OtaPhase.failed => (Icons.error, theme.colorScheme.error),
      _ => (Icons.system_update, theme.colorScheme.onSurface),
    };
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(children: [
              Icon(icon, color: color),
              const SizedBox(width: 8),
              Expanded(child: Text(updater.message)),
            ]),
            if (updater.running) ...[
              const SizedBox(height: 8),
              LinearProgressIndicator(value: updater.progress),
            ],
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                if (updater.phase == OtaPhase.uploading)
                  TextButton(onPressed: updater.cancel, child: const Text('Cancel')),
                if (!updater.running)
                  TextButton(onPressed: updater.clear, child: const Text('OK')),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
