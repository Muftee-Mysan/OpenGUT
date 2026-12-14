import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:permission_handler/permission_handler.dart';

import 'audio_buffer.dart';
import 'imu.dart';
import 'imu_tab.dart';
import 'live_tab.dart';
import 'opengut_ble.dart';
import 'playback_tab.dart';

void main() {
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

  @override
  void initState() {
    super.initState();
    // Redraw at ~30 fps, only when new audio or IMU data has arrived.
    _repaintTimer = Timer.periodic(const Duration(milliseconds: 33), (_) {
      if ((_buffer.version != _shownVersion || _imuBuffer.version != _shownImuVersion) && mounted) {
        setState(() {
          _shownVersion = _buffer.version;
          _shownImuVersion = _imuBuffer.version;
        });
      }
    });
  }

  @override
  void dispose() {
    _repaintTimer?.cancel();
    _scanSub?.cancel();
    _connSub?.cancel();
    _connection?.disconnect();
    super.dispose();
  }

  void _showError(Object error) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$error')));
  }

  Future<bool> _ensureBluetooth() async {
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
      await FlutterBluePlus.startScan(
        withServices: [OpenGutUuids.service],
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

  Future<void> _connect(BluetoothDevice device) async {
    await FlutterBluePlus.stopScan();
    setState(() => _phase = Phase.connecting);

    final connection = OpenGutConnection(
      device,
      onAudio: _buffer.addPacket,
      onStatus: (status) {
        if (mounted) setState(() => _status = status);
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
      _showError('Could not connect: $e');
      if (mounted) setState(() => _phase = Phase.idle);
      return;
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
        _showError('Disconnected from ${device.platformName}');
      }
    });

    _buffer.clear();
    _imuBuffer.clear();
    setState(() {
      _connection = connection;
      _phase = Phase.connected;
      _tab = 0;
    });
  }

  Future<void> _disconnect() async {
    final connection = _connection;
    setState(() {
      _phase = Phase.idle;
      _connection = null;
      _status = null;
      _imuStatus = null;
    });
    await connection?.disconnect();
  }

  @override
  Widget build(BuildContext context) {
    final connection = _connection;
    final connected = _phase == Phase.connected && connection != null;
    final hasImu = connected && connection.hasImu;
    final tab = (!hasImu && _tab == 2) ? 0 : _tab;

    return Scaffold(
      appBar: AppBar(
        title: Text(connected ? connection.device.platformName : 'OpenGUT Live'),
        actions: [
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
