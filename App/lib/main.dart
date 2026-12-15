import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:permission_handler/permission_handler.dart';

import 'audio_buffer.dart';
import 'files_tab.dart';
import 'firebase_options.dart';
import 'firmware.dart';
import 'firmware_page.dart';
import 'imu.dart';
import 'imu_tab.dart';
import 'live_tab.dart';
import 'opengut_ble.dart';
import 'playback_tab.dart';
import 'smp.dart';
import 'study/session_form.dart';
import 'study/session_tracker.dart';
import 'study/study_models.dart';
import 'study/study_page.dart';
import 'study/study_service.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // The study (Study page) needs Firebase; everything else works without it.
  try {
    await Firebase.initializeApp(options: kIsWeb ? StudyFirebase.web : StudyFirebase.android);
  } catch (e) {
    debugPrint('Firebase not available: $e');
  }
  runApp(const OpenGutApp());
}

class OpenGutApp extends StatelessWidget {
  const OpenGutApp({super.key});

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF2E7D6B);
    return MaterialApp(
      title: 'OpenGUT Live',
      theme: ThemeData(colorSchemeSeed: seed, useMaterial3: true),
      darkTheme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.dark, useMaterial3: true),
      home: const HomePage(),
    );
  }
}

enum Phase { idle, scanning, connecting, connected }

class HomePage extends StatefulWidget {
  const HomePage({super.key});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  final StereoRingBuffer _buffer = StereoRingBuffer(seconds: 5);
  final ImuBuffer _imuBuffer = ImuBuffer();
  Phase _phase = Phase.idle;
  int _tab = 0;
  List<ScanResult> _results = [];
  OpenGutConnection? _connection;
  OpenGutStatus? _status;
  ImuStatus? _imuStatus;
  int _shownVersion = -1;
  int _shownImuVersion = -1;
  Timer? _repaintTimer;
  StreamSubscription<List<ScanResult>>? _scanSub;
  StreamSubscription<BluetoothConnectionState>? _connSub;
  final FirmwareUpdater _updater = FirmwareUpdater();
  final ValueNotifier<BoardLink> _link = ValueNotifier(const BoardLink(null, null));
  bool _reconnecting = false;

  // Study: logs each board recording when signed in to a study.
  StreamSubscription<Object?>? _authSub;
  StreamSubscription<Membership?>? _memberSub;
  SessionTracker? _tracker;
  bool _studyFormOpen = false;

  void _publishLink() => _link.value = BoardLink(_connection, _status);

  @override
  void initState() {
    super.initState();
    _updater.addListener(() {
      if (mounted) setState(() {});
    });
    // Redraw at ~30 fps, only when new audio or IMU data has arrived.
    _repaintTimer = Timer.periodic(const Duration(milliseconds: 33), (_) {
      if ((_buffer.version != _shownVersion || _imuBuffer.version != _shownImuVersion) && mounted) {
        setState(() {
          _shownVersion = _buffer.version;
          _shownImuVersion = _imuBuffer.version;
        });
      }
    });
    _watchStudy();
  }

  void _watchStudy() {
    if (Firebase.apps.isEmpty) return;
    _authSub = StudyService.instance.authChanges().listen((user) {
      _memberSub?.cancel();
      _memberSub = null;
      _setMembership(null);
      if (user != null) {
        _memberSub = StudyService.instance
            .membership(user.uid)
            .listen(_setMembership, onError: (_) => _setMembership(null));
      }
    });
  }

  void _setMembership(Membership? m) {
    StudyService.instance.current.value = m;
    if (m == null) {
      _tracker?.dispose();
      _tracker = null;
    } else if (_tracker == null) {
      _tracker = SessionTracker(m);
    } else {
      _tracker!.membership = m;
    }
    if (mounted) setState(() {});
  }

  /// Board status for the study log: a recording starting or stopping.
  void _studyStatus(OpenGutConnection connection, OpenGutStatus status) {
    final tracker = _tracker;
    if (tracker == null) return;
    final wasActive = tracker.active;
    final ended = tracker.onStatus(status, deviceName: connection.device.platformName);
    if (!wasActive && tracker.active && !tracker.confirmed) {
      _editStudyContext(prompt: 'Recording started. Check that these are right for this recording.');
    }
    if (ended) _logRecordingFile(connection);
  }

  /// The newest recording on the card is the one that just ended.
  Future<void> _logRecordingFile(OpenGutConnection connection) async {
    try {
      final files = await connection.listFiles();
      final newest = files.where((f) => f.isRecording).firstOrNull;
      if (newest != null) _tracker?.setRecordingFile(newest.name);
    } catch (e) {
      debugPrint('Could not find the recording file: $e');
    }
  }

  /// "About this recording" form; [prompt] when asked as a recording starts.
  Future<void> _editStudyContext({String? prompt}) async {
    final tracker = _tracker;
    if (tracker == null || _studyFormOpen || !mounted) return;
    _studyFormOpen = true;
    try {
      final result = await showSessionForm(context, tracker.membership, tracker.context, prompt: prompt);
      if (result != null) _tracker?.updateContext(result);
    } finally {
      _studyFormOpen = false;
    }
  }

  void _openStudy() {
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const StudyPage()));
  }

  @override
  void dispose() {
    _repaintTimer?.cancel();
    _scanSub?.cancel();
    _connSub?.cancel();
    _connection?.disconnect();
    _updater.dispose();
    _link.dispose();
    _authSub?.cancel();
    _memberSub?.cancel();
    _tracker?.dispose();
    super.dispose();
  }

  void _showError(Object error) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$error')));
  }

  /// Services the page uses besides the OpenGUT one. A browser hides every
  /// service the page did not name when the user picked the board.
  static final List<Guid> _webServices = [
    OpenGutUuids.deviceInfo,
    ImuUuids.service,
    smpServiceUuid,
  ];

  Future<bool> _ensureBluetooth() async {
    if (kIsWeb) {
      // The browser asks for permission itself when the user picks a board.
      if (!await FlutterBluePlus.isSupported) {
        _showError('This browser has no Web Bluetooth. Use Chrome or Edge on a computer '
            'or an Android phone (not Safari or iPhone).');
        return false;
      }
      return true;
    }
    final granted = await [Permission.bluetoothScan, Permission.bluetoothConnect].request();
    if (granted.values.any((s) => !s.isGranted)) {
      _showError('Bluetooth permission is needed to find the OpenGUT board.');
      return false;
    }

    if (FlutterBluePlus.adapterStateNow != BluetoothAdapterState.on) {
      try {
        await FlutterBluePlus.turnOn();
      } catch (_) {
        _showError('Please turn Bluetooth on.');
        return false;
      }
    }
    return true;
  }

  Future<void> _scan() async {
    if (!await _ensureBluetooth()) return;

    setState(() {
      _phase = Phase.scanning;
      _results = [];
    });

    await _scanSub?.cancel();
    _scanSub = FlutterBluePlus.scanResults.listen((results) {
      if (mounted) setState(() => _results = results);
    });

    try {
      // In a browser this opens its board picker; the chosen board comes back
      // as the only scan result.
      await FlutterBluePlus.startScan(
        withServices: [OpenGutUuids.service],
        webOptionalServices: _webServices,
        timeout: const Duration(seconds: 10),
      );
      await FlutterBluePlus.isScanning.where((scanning) => !scanning).first;
    } catch (e) {
      _showError(e);
    }

    if (mounted && _phase == Phase.scanning) {
      setState(() => _phase = Phase.idle);
    }
  }

  /// Connects; [quiet] when reconnecting after a firmware update.
  Future<bool> _connect(BluetoothDevice device, {bool quiet = false}) async {
    await FlutterBluePlus.stopScan();
    setState(() => _phase = Phase.connecting);

    final connection = OpenGutConnection(
      device,
      onAudio: _buffer.addPacket,
      onStatus: (status) {
        if (mounted) setState(() => _status = status);
        _publishLink();
        final current = _connection;
        if (current != null) _studyStatus(current, status);
      },
      onImuPacket: _imuBuffer.addPacket,
      onImuStatus: (status) {
        if (mounted) setState(() => _imuStatus = status);
      },
    );

    try {
      await connection.connect();
    } catch (e) {
      await connection.disconnect();
      if (!quiet) _showError('Could not connect: $e');
      if (mounted) setState(() => _phase = Phase.idle);
      return false;
    }

    await _connSub?.cancel();
    _connSub = device.connectionState.listen((state) {
      if (state == BluetoothConnectionState.disconnected && mounted && _phase == Phase.connected) {
        setState(() {
          _phase = Phase.idle;
          _connection = null;
          _status = null;
          _imuStatus = null;
        });
        _publishLink();
        if (_updater.expectsReconnect) {
          _reconnectAfterUpdate(device); // the board restarts into the new firmware
        } else {
          _showError('Disconnected from ${device.platformName}');
        }
      }
    });

    _buffer.clear();
    _imuBuffer.clear();
    setState(() {
      _connection = connection;
      _phase = Phase.connected;
      if (!quiet) _tab = 0;
    });
    _publishLink();
    return true;
  }

  /// After an update the board restarts, swaps the firmware (~30 s) and
  /// advertises again: find it, reconnect, and let the updater check it.
  Future<void> _reconnectAfterUpdate(BluetoothDevice device) async {
    if (_reconnecting) return;
    _reconnecting = true;
    final deadline = DateTime.now().add(const Duration(seconds: 150));
    try {
      await Future.delayed(const Duration(seconds: 5));
      while (mounted && DateTime.now().isBefore(deadline) && _updater.expectsReconnect) {
        // A browser cannot scan without asking the user again, but it can
        // reconnect to the board picked before.
        if (kIsWeb) {
          if (await _connect(device, quiet: true)) {
            final connection = _connection;
            if (connection != null) await _updater.verify(connection);
            if (!_updater.expectsReconnect) return;
            continue;
          }
          await Future.delayed(const Duration(seconds: 3));
          continue;
        }
        BluetoothDevice? found;
        final sub = FlutterBluePlus.onScanResults.listen((results) {
          for (final r in results) {
            if (r.device.remoteId == device.remoteId) found = r.device;
          }
          if (found != null) FlutterBluePlus.stopScan();
        });
        try {
          await FlutterBluePlus.startScan(
              withServices: [OpenGutUuids.service], timeout: const Duration(seconds: 8));
          await FlutterBluePlus.isScanning.where((scanning) => !scanning).first;
        } catch (_) {
        } finally {
          await sub.cancel();
        }
        final target = found;
        if (target != null && await _connect(target, quiet: true)) {
          final connection = _connection;
          if (connection != null) await _updater.verify(connection);
          // Still waiting: the board dropped the link during the check (a
          // failed test boot rolling back). Find it again and re-check.
          if (!_updater.expectsReconnect) return;
          continue;
        }
        await Future.delayed(const Duration(seconds: 2));
      }
      if (_updater.expectsReconnect) _updater.reconnectFailed();
    } finally {
      _reconnecting = false;
    }
  }

  void _openFirmware() {
    Navigator.of(context).push(MaterialPageRoute<void>(
      builder: (_) => FirmwarePage(link: _link, updater: _updater),
    ));
  }

  Future<void> _disconnect() async {
    final connection = _connection;
    setState(() {
      _phase = Phase.idle;
      _connection = null;
      _status = null;
      _imuStatus = null;
    });
    _publishLink();
    await connection?.disconnect();
  }

  @override
  Widget build(BuildContext context) {
    final connection = _connection;
    final connected = _phase == Phase.connected && connection != null;
    final hasImu = connected && connection.hasImu;
    final tabCount = hasImu ? 4 : 3;
    final tab = _tab < tabCount ? _tab : 0;

    return Scaffold(
      appBar: AppBar(
        title: Text(connected ? connection.device.platformName : 'OpenGUT Live'),
        actions: [
          if (Firebase.apps.isNotEmpty)
            IconButton(
              tooltip: 'Study',
              icon: Icon(_tracker?.active ?? false ? Icons.science : Icons.science_outlined),
              onPressed: _openStudy,
            ),
          if (connected || _updater.running)
            IconButton(
              tooltip: 'Board firmware',
              icon: Icon(_updater.running ? Icons.downloading : Icons.system_update_alt),
              onPressed: _openFirmware,
            ),
          if (connected)
            IconButton(
              tooltip: 'Disconnect',
              icon: const Icon(Icons.link_off),
              onPressed: _disconnect,
            ),
        ],
      ),
      body: SafeArea(
        child: switch (_phase) {
          Phase.idle || Phase.scanning => _buildScanner(context),
          Phase.connecting => const Center(child: CircularProgressIndicator()),
          Phase.connected => IndexedStack(
              index: tab,
              children: [
                LiveTab(
                  connection: connection!,
                  status: _status,
                  buffer: _buffer,
                  onError: _showError,
                  studyCard: _tracker == null
                      ? null
                      : StudyRecordingCard(tracker: _tracker!, onEdit: _editStudyContext),
                ),
                PlaybackTab(
                  connection: connection,
                  status: _status,
                  onError: _showError,
                ),
                if (hasImu)
                  ImuTab(
                    connection: connection,
                    status: _status,
                    imuStatus: _imuStatus,
                    buffer: _imuBuffer,
                    onError: _showError,
                  ),
                FilesTab(
                  key: ValueKey(connection.device.remoteId),
                  connection: connection,
                  status: _status,
                  onError: _showError,
                ),
              ],
            ),
        },
      ),
      bottomNavigationBar: connected
          ? NavigationBar(
              selectedIndex: tab,
              onDestinationSelected: (i) => setState(() => _tab = i),
              destinations: [
                const NavigationDestination(icon: Icon(Icons.graphic_eq), label: 'Live'),
                const NavigationDestination(icon: Icon(Icons.library_music), label: 'Playback'),
                if (hasImu) const NavigationDestination(icon: Icon(Icons.screen_rotation_alt), label: 'IMU'),
                const NavigationDestination(icon: Icon(Icons.sd_card), label: 'Files'),
              ],
            )
          : null,
    );
  }

  Widget _buildScanner(BuildContext context) {
    final scanning = _phase == Phase.scanning;
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          FilledButton.icon(
            onPressed: scanning ? null : _scan,
            icon: scanning
                ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.bluetooth_searching),
            label: Text(scanning ? 'Scanning…' : 'Find OpenGUT board'),
          ),
          const SizedBox(height: 16),
          if (_results.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 32),
              child: Text(
                scanning ? 'Looking for boards…' : 'Turn the PCB on, then tap "Find OpenGUT board".',
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.bodyMedium,
              ),
            ),
          Expanded(
            child: ListView(
              children: [
                for (final result in _results)
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.graphic_eq),
                      title: Text(result.device.platformName.isNotEmpty
                          ? result.device.platformName
                          : result.advertisementData.advName),
                      subtitle: Text('${result.device.remoteId}  ·  ${result.rssi} dBm'),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => _connect(result.device),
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
