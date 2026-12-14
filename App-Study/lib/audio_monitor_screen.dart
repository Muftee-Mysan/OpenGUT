import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

import 'ble_audio_manager.dart';
import 'detection.dart';
import 'ota/firmware_release.dart';
import 'ota/firmware_update_screen.dart';
import 'ota/firmware_updater.dart';
import 'postprocess.dart';
import 'study/session_form.dart';
import 'study/session_tracker.dart';
import 'study/study_models.dart';
import 'study/study_tab.dart';
import 'tabs/activity_tab.dart';
import 'tabs/device_tab.dart';
import 'tabs/live_sound_tab.dart';
import 'tabs/sd_recordings_tab.dart';
import 'theme.dart';
import 'tabs/analysis_tab.dart';

/// App shell: owns the Bluetooth connection and shows four tabs.
///
///   Device      find / connect, what the device is doing, link quality
///   Activity    bowel-sound detection from the board's model
///   Live sound  live audio on / off, left and right microphone waveforms
///   Recordings  record to the SD card; the card's recordings, play them
///   Study       my session log (participant) or the supervisor dashboard
///
/// Every recording is logged to the study automatically ([SessionTracker]):
/// who, start / end time, duration, and the position, meal and feelings
/// chosen in "This recording".
///
/// The [BleAudioManager] lives here, not in a tab, so switching tabs never
/// drops the connection, the recording or the detection history.
///
/// Firmware updates: after each connection the app checks Firestore for a
/// newer firmware release. The firmware button in the app bar (phones only,
/// while connected) opens [FirmwareUpdateScreen]; it shows a dot when an
/// update is available.
class AudioMonitorScreen extends StatefulWidget {
  final Membership membership;

  const AudioMonitorScreen({super.key, required this.membership});

  @override
  State<AudioMonitorScreen> createState() => _AudioMonitorScreenState();
}

class _AudioMonitorScreenState extends State<AudioMonitorScreen> {
  static const int _tabDevice = 0;
  static const int _tabActivity = 1;
  static const int _tabLive = 2;
  static const int _tabRecordings = 3;
  static const int _tabAnalysis = 4;
  static const int _tabStudy = 5;
  static const List<String> _titles = ['Device', 'Gut activity', 'Live sound', 'Recordings', 'Analysis', 'Study'];

  final BleAudioManager _manager = BleAudioManager();
  late final SessionTracker _tracker = SessionTracker(_manager, widget.membership);
  bool _formOpen = false;
  int _tab = _tabDevice;

  SdRecording? _analysisFile;
  int _analysisRequest = 0;

  bool _isScanning = false;
  bool _isConnecting = false;
  bool _isConnected = false;
  bool _scannedNothing = false; // last scan finished without finding a device
  String? _connectError;

  /// Newer firmware for the connected device, or null.
  FirmwareRelease? _firmwareUpdate;
  bool _firmwareScreenOpen = false;

  final List<BluetoothDevice> _foundDevices = [];

  final List<StreamSubscription<dynamic>> _subs = [];
  Timer? _phoneRecTicker; // elapsed time of "saving to phone"
  Timer? _uiTicker; // "x s ago" labels and link stats while connected

  @override
  void initState() {
    super.initState();

    _tracker.addListener(_onTrackerChanged);

    _subs.add(_manager.connectionStream.listen((connected) {
      _uiTicker?.cancel();
      if (connected) {
        _uiTicker = Timer.periodic(Duration(seconds: 2), (_) {
          if (mounted) setState(() {});
        });
        _checkFirmware();
      }
      if (!mounted) return;
      setState(() {
        _isConnected = connected;
        if (connected) _connectError = null;
        if (!connected) _firmwareUpdate = null;
      });
    }));

    // The device streams audio only while it is recording to the SD card.
    // Each recording is logged as a study session.
    _subs.add(_manager.recordingStream.listen((recording) {
      _tracker.onRecordingChanged(recording);
      if (!mounted) return;
      setState(() {});
      if (recording && !_tracker.confirmed) {
        _editContext(
          prompt: 'Recording started. Check that these are right for this recording.',
        );
      }
    }));

    _subs.add(_manager.deviceStream.listen((device) {
      if (!_foundDevices.any((d) => d.remoteId == device.remoteId)) {
        if (mounted) setState(() => _foundDevices.add(device));
      }
    }));

    // Saving to the phone: refresh the elapsed time once a second.
    _subs.add(_manager.phoneRecordingStream.listen((saving) {
      _phoneRecTicker?.cancel();
      if (saving) {
        final name = _manager.phoneRecording?.fileName;
        if (name != null) _tracker.onPhoneFile(name);
        _phoneRecTicker = Timer.periodic(Duration(seconds: 1), (_) {
          if (mounted) setState(() {});
        });
      }
      if (mounted) setState(() {});
    }));

    // Recording / live audio changes: refresh the tabs right away.
    _subs.add(_manager.deviceStateStream.listen((_) {
      if (mounted) setState(() {});
    }));

    // The SD card file of each new recording goes into the study log.
    _subs.add(_manager.recordingFileStream.listen(_tracker.onPhoneFile));

    _subs.add(_manager.detectionStream.listen((_) {
      if (mounted) setState(() {});
    }));

    _subs.add(_manager.savedFileStream.listen((name) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(kIsWeb ? 'Downloaded $name' : 'Saved $name'),
          action: SnackBarAction(
            label: 'View',
            onPressed: () => setState(() => _tab = _tabRecordings),
          ),
        ),
      );
    }));
  }

  @override
  void didUpdateWidget(AudioMonitorScreen old) {
    super.didUpdateWidget(old);
    if (old.membership != widget.membership) _tracker.membership = widget.membership;
  }

  @override
  void dispose() {
    for (final s in _subs) {
      s.cancel();
    }
    _phoneRecTicker?.cancel();
    _uiTicker?.cancel();
    _tracker.removeListener(_onTrackerChanged);
    _tracker.dispose(); // logs the end of a running session
    _manager.dispose();
    super.dispose();
  }

  void _onTrackerChanged() {
    if (mounted) setState(() {});
  }

  /// "About this recording" form; [prompt] when asked automatically.
  Future<void> _editContext({String? prompt}) async {
    if (_formOpen) return;
    _formOpen = true;
    try {
      final result = await showSessionForm(
        context,
        _tracker.membership,
        _tracker.context,
        prompt: prompt,
      );
      if (result != null) _tracker.updateContext(result);
    } finally {
      _formOpen = false;
    }
  }

  // ── Firmware updates ──────────────────────────────────────────────────────

  Future<void> _checkFirmware() async {
    final update = await findFirmwareUpdate(_manager);
    if (!mounted || !_manager.isConnected) return;
    setState(() => _firmwareUpdate = update);

    final messenger = ScaffoldMessenger.of(context);
    messenger.hideCurrentSnackBar(); // an old "available" banner

    // Mention it once per connection, unless the firmware page is open
    // (it reconnects by itself at the end of an update).
    if (update != null && !_firmwareScreenOpen) {
      final bar = messenger.showSnackBar(
        SnackBar(
          content: Text('Firmware ${update.version} is available for the device.'),
          duration: Duration(seconds: 6),
          action: SnackBarAction(label: 'Update', onPressed: _openFirmware),
        ),
      );
      // Newer Flutter keeps SnackBars with a button until tapped.
      Future.delayed(const Duration(seconds: 6), () {
        try {
          bar.close();
        } catch (_) {}
      });
    }
  }

  Future<void> _openFirmware() async {
    if (_firmwareScreenOpen) return;
    _firmwareScreenOpen = true;
    ScaffoldMessenger.of(context).hideCurrentSnackBar();
    try {
      await Navigator.of(context).push(MaterialPageRoute<void>(
        builder: (_) => FirmwareUpdateScreen(manager: _manager),
      ));
    } finally {
      _firmwareScreenOpen = false;
    }
    if (mounted && _manager.isConnected) _checkFirmware();
  }
  // ── Actions ───────────────────────────────────────────────────────────────

  Future<void> _startScan() async {
    setState(() {
      _isScanning = true;
      _scannedNothing = false;
      _connectError = null;
      _foundDevices.clear();
    });

    try {
      await _manager.startScan(timeout: Duration(seconds: 10));
    } catch (e) {
      if (!mounted) return;
      final text = '$e';
      setState(() {
        _isScanning = false;
        // Closing Chrome's device chooser isn't an error.
        if (!text.contains('cancelled')) {
          _connectError = kIsWeb
              ? 'The browser could not search for the device. Check that '
                  'Bluetooth is on, then click Find device again.'
              : 'Could not search for the device: $e';
        }
      });
      return;
    }

    if (!mounted) return;
    setState(() {
      _isScanning = false;
      _scannedNothing = _foundDevices.isEmpty;
    });

    // In the browser the device was already chosen in Chrome's list:
    // connect straight away instead of asking for a second click.
    if (kIsWeb && _foundDevices.length == 1 && !_manager.isConnected) {
      await _connect(_foundDevices.first);
    }
  }

  Future<void> _connect(BluetoothDevice device) async {
    setState(() {
      _isConnecting = true;
      _connectError = null;
    });
    try {
      await _manager.connectToDevice(device);
    } catch (e) {
      if (mounted) setState(() => _connectError = 'Could not connect: $e');
    } finally {
      if (mounted) setState(() => _isConnecting = false);
    }
  }

  Future<void> _disconnect() => _manager.disconnect();

  /// True while the newest model result contains a bowel-sound event
  /// (after the same post-processing the Activity tab uses).
  bool get _bowelSoundNow {
    final h = _manager.detectionHistory;
    if (!_manager.isRecording || h.isEmpty) return false;
    final labels = postprocessHistory(h);
    return labels.isNotEmpty && eventsFromLabels(labels.last).isNotEmpty;
  }

  // ── UI ────────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(_tab == _tabStudy && widget.membership.isManager
            ? widget.membership.org.name
            : _titles[_tab]),
        actions: [
          if (_manager.isRecording) const _RecChip(),
          if (_isConnected && FirmwareUpdater.supported)
            IconButton(
              tooltip: _firmwareUpdate != null
                  ? 'Firmware ${_firmwareUpdate!.version} available'
                  : 'Device firmware',
              onPressed: _openFirmware,
              icon: Badge(
                isLabelVisible: _firmwareUpdate != null,
                backgroundColor: context.okColor,
                smallSize: 9,
                child: Icon(Icons.system_update),
              ),
            ),
          SizedBox(width: 12),
        ],
      ),
      body: SafeArea(
        // IndexedStack keeps every tab's state (scroll position, display
        // settings) while another tab is shown.
        child: IndexedStack(
          index: _tab,
          children: [
            DeviceTab(
              manager: _manager,
              connected: _isConnected,
              connecting: _isConnecting,
              scanning: _isScanning,
              scannedNothing: _scannedNothing,
              errorText: _connectError,
              devices: _foundDevices,
              onScan: _startScan,
              onConnect: _connect,
              onDisconnect: _disconnect,
              onOpenActivity: () => setState(() => _tab = _tabActivity),
              studyCard: SessionContextCard(tracker: _tracker, onEdit: _editContext),
            ),
            ActivityTab(manager: _manager, connected: _isConnected),
            LiveSoundTab(manager: _manager, active: _tab == _tabLive, connected: _isConnected),
            SdRecordingsTab(
              manager: _manager,
              connected: _isConnected,
              active: _tab == _tabRecordings,
              tracker: _tracker,
              onOpen: (rec) => setState(() {      // optional now, can stay or go
                _analysisFile = rec;
                _analysisRequest++;
                _tab = _tabAnalysis;
              }),
            ),
            AnalysisTab(
              manager: _manager,
              connected: _isConnected,
              active: _tab == _tabAnalysis,
              requested: _analysisFile,
              requestId: _analysisRequest,
            ),
            StudyTab(membership: widget.membership),
          ],
        ),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        destinations: [
          NavigationDestination(
            icon: Icon(_isConnected ? Icons.bluetooth_connected : Icons.bluetooth),
            label: 'Device',
          ),
          NavigationDestination(
            // Orange dot while a bowel sound is being detected.
            icon: Badge(
              isLabelVisible: _bowelSoundNow,
              backgroundColor: kEventColor,
              smallSize: 9,
              child: Icon(Icons.graphic_eq),
            ),
            label: 'Activity',
          ),
          NavigationDestination(icon: Icon(Icons.show_chart), label: 'Live sound'),
          NavigationDestination(icon: Icon(Icons.folder_open), label: 'Recordings'),
          NavigationDestination(icon: Icon(Icons.insights), label: 'Analysis'),
          NavigationDestination(
            icon: Icon(widget.membership.isManager
                ? Icons.admin_panel_settings_outlined
                : Icons.science_outlined),
            label: widget.membership.isManager ? 'Supervisor' : 'Study',
          ),
        ],
      ),
    );
  }
}

/// Red "REC" marker in the app bar, visible on every tab while recording.
class _RecChip extends StatelessWidget {
  const _RecChip();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: context.recordColor.withOpacity(0.15),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: context.recordColor.withOpacity(0.7)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.fiber_manual_record, color: context.recordColor, size: 12),
          SizedBox(width: 4),
          Text('REC',
              style: TextStyle(
                  color: context.recordColor, fontSize: 12, fontWeight: FontWeight.w700, letterSpacing: 1)),
        ],
      ),
    );
  }
}
