import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../theme.dart';
import '../widgets/live_waveform.dart';

/// Live sound tab (same layout as the OpenGUT Live app): both microphones
/// as scrolling waveforms of the last 5 seconds at one shared zoom, how
/// much audio arrived / was lost, and Start / Stop live view.
///
/// Live audio is independent of recording to the SD card (Recordings tab).
/// The waveforms repaint ~30 times a second while this tab is on screen.
class LiveSoundTab extends StatefulWidget {
  final BleAudioManager manager;
  final bool active;
  final bool connected;

  const LiveSoundTab({
    super.key,
    required this.manager,
    required this.active,
    this.connected = true,
  });

  @override
  State<LiveSoundTab> createState() => _LiveSoundTabState();
}

class _LiveSoundTabState extends State<LiveSoundTab> {
  static const int _windowSeconds = 5;

  /// Fixed vertical zoom steps, the same for both channels so they compare.
  static const List<int> _zoomSteps = [1, 2, 4, 8, 16, 32, 64];
  static int _zoomIndex = 3; // ×8; kept while the app is open

  BleAudioManager get _m => widget.manager;

  Int16List _left = Int16List(0);
  Int16List _right = Int16List(0);
  int _shownVersion = -1;
  Timer? _repaint;
  StreamSubscription<int>? _stateSub;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _stateSub = _m.deviceStateStream.listen((_) {
      if (mounted) setState(() => _busy = false);
    });
    _syncTimer();
  }

  @override
  void didUpdateWidget(LiveSoundTab old) {
    super.didUpdateWidget(old);
    _syncTimer();
  }

  @override
  void dispose() {
    _repaint?.cancel();
    _stateSub?.cancel();
    super.dispose();
  }

  /// Redraw at ~30 fps while the tab is visible, only when new audio came.
  void _syncTimer() {
    if (widget.active && _repaint == null) {
      _repaint = Timer.periodic(const Duration(milliseconds: 33), (_) => _pull());
    } else if (!widget.active) {
      _repaint?.cancel();
      _repaint = null;
    }
  }

  void _pull() {
    final version = _m.packetsReceived + _m.framesLost;
    if (version == _shownVersion || !mounted) return;
    final n = _m.sampleRate * _windowSeconds;
    if (_left.length != n) {
      _left = Int16List(n);
      _right = Int16List(n);
    }
    _m.channelBuffers[0].copyLatest(_left);
    _m.channelBuffers[_m.channels > 1 ? 1 : 0].copyLatest(_right);
    setState(() => _shownVersion = version);
  }

  Future<void> _toggle() async {
    final on = _m.isStreaming;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      on ? await _m.stopLiveAudio() : await _m.startLiveAudio();
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.active) return const SizedBox.shrink();

    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final zoom = _zoomSteps[_zoomIndex];
    final received = _m.framesReceived;
    final lost = _m.framesLost;
    final total = received + lost;
    final lostPercent = total == 0 ? 0.0 : 100 * lost / total;
    final rate = _m.sampleRate > 0 ? _m.sampleRate : 1;
    final canControl = widget.connected && _m.canControl;
    final streaming = _m.isStreaming;

    String? note;
    if (!widget.connected) {
      note = 'Connect the device on the Device tab to see the microphones.';
    } else if (!_m.canControl) {
      note = 'Update the device firmware (↑ at the top) to start live view from here.';
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (note != null)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Text(note, style: theme.textTheme.bodyMedium, textAlign: TextAlign.center),
              ),
            ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(_error!,
                  textAlign: TextAlign.center,
                  style: theme.textTheme.bodySmall?.copyWith(color: scheme.error)),
            ),
          Expanded(
            child: _ChannelView(
              title: 'Ambient mic (MK1 · left)',
              samples: _left,
              color: scheme.primary,
              zoom: zoom,
              version: _shownVersion,
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: _ChannelView(
              title: 'Body mic (MK2 · right)',
              samples: _right,
              color: scheme.tertiary,
              zoom: zoom,
              version: _shownVersion,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Last $_windowSeconds s · ±${(100 / zoom).toStringAsFixed(_zoomIndex > 2 ? 1 : 0)} % full scale · '
            '${(received / rate).toStringAsFixed(0)} s received · '
            'lost ${lostPercent.toStringAsFixed(1)} %',
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_busy || !canControl) ? null : _toggle,
                  icon: _busy
                      ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : Icon(streaming ? Icons.visibility_off : Icons.visibility),
                  label: Text(streaming ? 'Stop live view' : 'Start live view'),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.outlined(
                tooltip: 'Zoom out',
                icon: const Icon(Icons.zoom_out),
                onPressed: _zoomIndex > 0 ? () => setState(() => _zoomIndex--) : null,
              ),
              SizedBox(
                width: 44,
                child: Text('×$zoom', textAlign: TextAlign.center, style: theme.textTheme.labelLarge),
              ),
              IconButton.outlined(
                tooltip: 'Zoom in',
                icon: const Icon(Icons.zoom_in),
                onPressed:
                    _zoomIndex < _zoomSteps.length - 1 ? () => setState(() => _zoomIndex++) : null,
              ),
            ],
          ),
          if (_m.isRecording)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text('The device is also recording to the SD card.',
                  textAlign: TextAlign.center,
                  style: theme.textTheme.bodySmall?.copyWith(color: context.recordColor)),
            ),
        ],
      ),
    );
  }
}

class _ChannelView extends StatelessWidget {
  final String title;
  final Int16List samples;
  final Color color;
  final int zoom;
  final int version;

  const _ChannelView({
    required this.title,
    required this.samples,
    required this.color,
    required this.zoom,
    required this.version,
  });

  @override
  Widget build(BuildContext context) {
    return Card(
      clipBehavior: Clip.antiAlias,
      child: Padding(
        padding: const EdgeInsets.all(8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(title, style: Theme.of(context).textTheme.labelLarge),
            const SizedBox(height: 4),
            Expanded(
              child: RepaintBoundary(
                child: CustomPaint(
                  size: Size.infinite,
                  painter: LiveWaveformPainter(
                    samples: samples,
                    color: color,
                    zoom: zoom,
                    version: version,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
