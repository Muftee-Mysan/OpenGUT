import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:permission_handler/permission_handler.dart';

import 'audio_monitor_screen.dart';
import 'desktop_home.dart';
import 'firebase_options.dart';
import 'theme.dart';
import 'study/auth_screens.dart';

void main() async {
  WidgetsFlutterBinding.ensureInitialized();

  // Study accounts and session logs (lib/firebase_options.dart is made by
  // `flutterfire configure`).
  await Firebase.initializeApp(options: DefaultFirebaseOptions.currentPlatform);

  // Set log level for flutter_blue_plus (phones and browser)
  if (hasDeviceLink) FlutterBluePlus.setLogLevel(LogLevel.warning);

  runApp(const AudioMonitorApp());
}

/// Android / iOS phone.
bool get isMobile =>
    !kIsWeb &&
    (defaultTargetPlatform == TargetPlatform.android || defaultTargetPlatform == TargetPlatform.iOS);

/// Phones and the browser (Chrome / Edge, Web Bluetooth) connect to the
/// device; the Windows app shows the study dashboard only.
bool get hasDeviceLink => kIsWeb || isMobile;

class AudioMonitorApp extends StatelessWidget {
  const AudioMonitorApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'OpenGUT',
      debugShowCheckedModeBanner: false,
      // Same look as the OpenGUT Live app: one seed color, light or dark
      // following the phone's setting.
      theme: buildAppTheme(Brightness.light),
      darkTheme: buildAppTheme(Brightness.dark),
      themeMode: ThemeMode.system,
      home: isMobile
          ? const _PermissionGate() // Bluetooth permissions first
          : kIsWeb
              // The browser asks for Bluetooth itself when you pick the device.
              ? StudyGate(builder: (membership) => AudioMonitorScreen(membership: membership))
              : StudyGate(builder: (membership) => DesktopHome(membership: membership)),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Permission gate
//
// BLE requires runtime permissions on both Android and iOS before any
// scanning or connection can happen. This widget requests them upfront
// and only shows the main screen once they are granted.
// ─────────────────────────────────────────────────────────────────────────────
class _PermissionGate extends StatefulWidget {
  const _PermissionGate();

  @override
  State<_PermissionGate> createState() => _PermissionGateState();
}

class _PermissionGateState extends State<_PermissionGate> {
  _PermissionStatus _status = _PermissionStatus.checking;

  @override
  void initState() {
    super.initState();
    _requestPermissions();
  }

  Future<void> _requestPermissions() async {
    // iOS only needs bluetooth permission
    // Android 12+ needs BLUETOOTH_SCAN + BLUETOOTH_CONNECT
    // Android 11 and below also needs location
    final List<Permission> required = defaultTargetPlatform == TargetPlatform.android
        ? [
            Permission.bluetoothScan,
            Permission.bluetoothConnect,
            Permission.location,
          ]
        : [
            Permission.bluetooth,
          ];

    final results = await required.request();

    final allGranted = results.values.every(
      (status) => status == PermissionStatus.granted,
    );

    setState(() {
      _status = allGranted
          ? _PermissionStatus.granted
          : _PermissionStatus.denied;
    });
  }

  @override
  Widget build(BuildContext context) {
    return switch (_status) {
      _PermissionStatus.checking => const _SplashScreen(),
      // Signed in and in a study -> the app.
      _PermissionStatus.granted  => StudyGate(
          builder: (membership) => AudioMonitorScreen(membership: membership),
        ),
      _PermissionStatus.denied   => const _PermissionDeniedScreen(),
    };
  }
}

enum _PermissionStatus { checking, granted, denied }

// ─────────────────────────────────────────────────────────────────────────────
// Splash — shown while permissions are being requested
// ─────────────────────────────────────────────────────────────────────────────
class _SplashScreen extends StatelessWidget {
  const _SplashScreen();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.graphic_eq, size: 64, color: context.colors.primary),
            const SizedBox(height: 24),
            Text('OpenGUT', style: Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height: 12),
            Text(
              'Requesting Bluetooth permissions...',
              style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: context.mutedText),
            ),
            const SizedBox(height: 24),
            const CircularProgressIndicator(),
          ],
        ),
      ),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Permission denied — shown if the user rejects BLE permissions
// ─────────────────────────────────────────────────────────────────────────────
class _PermissionDeniedScreen extends StatelessWidget {
  const _PermissionDeniedScreen();

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Scaffold(
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.bluetooth_disabled, size: 64, color: context.colors.error),
              const SizedBox(height: 24),
              Text('Bluetooth permission required',
                  style: text.titleLarge, textAlign: TextAlign.center),
              const SizedBox(height: 12),
              Text(
                'This app needs Bluetooth access to receive '
                'audio from the recording device.\n\n'
                'Please grant Bluetooth permission in Settings.',
                style: text.bodyMedium?.copyWith(color: context.mutedText),
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 24),
              FilledButton.icon(
                onPressed: openAppSettings,
                icon: const Icon(Icons.settings),
                label: const Text('Open Settings'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
