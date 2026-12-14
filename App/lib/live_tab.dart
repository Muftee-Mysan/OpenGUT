import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'audio_buffer.dart';
import 'opengut_ble.dart';
import 'waveform_painter.dart';

String formatElapsed(int ms) {
  final seconds = ms ~/ 1000;
  final minutes = seconds ~/ 60;
  return '${minutes.toString().padLeft(2, '0')}:${(seconds % 60).toString().padLeft(2, '0')}';
}

/// Mode selector and Start/Stop, mirroring the PCB buttons. The board's Status
/// is the source of truth, so button presses on the PCB show up here too.
class ModeCard extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final void Function(Object error) onError;

  const ModeCard({super.key, required this.connection, required this.status, required this.onError});

  @override
  State<ModeCard> createState() => _ModeCardState();
}

class _ModeCardState extends State<ModeCard> {
  bool _busy = false;

  Future<void> _run(Future<void> Function() action) async {
    setState(() => _busy = true);
    try {
      await action();
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final status = widget.status;
    final running = status?.modeRunning ?? false;
    final mode = status?.mode ?? BoardMode.record;
    final theme = Theme.of(context);

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SegmentedButton<BoardMode>(
              segments: [
                for (final m in BoardMode.values) ButtonSegment(value: m, label: Text(m.label)),
              ],
              selected: {mode},
              showSelectedIcon: false,
              onSelectionChanged: (running || _busy || status == null)
                  ? null
                  : (selection) => _run(() => widget.connection.selectMode(selection.first)),
            ),
            const SizedBox(height: 8),
            Text(
              mode == BoardMode.playback && (status?.playbackFile.isNotEmpty ?? false)
                  ? '${mode.description}: ${status!.playbackFile}'
                  : mode.description,
              style: theme.textTheme.bodySmall,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: running
                      ? FilledButton.tonalIcon(
                          onPressed: _busy ? null : () => _run(widget.connection.stopMode),
                          icon: const Icon(Icons.stop),
                          label: Text('Stop ${mode.label.toLowerCase()} · ${formatElapsed(status!.modeElapsedMs)}'),
                        )
                      : FilledButton.icon(
                          onPressed: (_busy || status == null) ? null : () => _run(widget.connection.startMode),
                          icon: Icon(mode == BoardMode.record ? Icons.fiber_manual_record : Icons.play_arrow),
                          label: Text('Start ${mode.label.toLowerCase()}'),
                        ),
                ),
              ],
            ),
            if (running && mode == BoardMode.record && (status?.version ?? 0) >= 3 && status!.imuPresent)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  status.imuLogging ? 'IMU: logging to _imu.csv' : 'IMU: not logging (see the IMU tab)',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: status.imuLogging ? theme.colorScheme.primary : theme.colorScheme.error,
                  ),
                  textAlign: TextAlign.center,
                ),
              ),
            if (!running && (status?.lastResult ?? 0) < 0)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'Last run failed: ${OpenGutException(status!.lastResult)}',
                  style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.error),
                  textAlign: TextAlign.center,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class LiveTab extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final StereoRingBuffer buffer;
  final void Function(Object error) onError;

  /// The study's "This recording" card, when signed in to a study.
  final Widget? studyCard;

  const LiveTab({
    super.key,
    required this.connection,
    required this.status,
    required this.buffer,
    required this.onError,
    this.studyCard,
  });

  @override
  State<LiveTab> createState() => _LiveTabState();
}

class _LiveTabState extends State<LiveTab> {
  /// Fixed vertical zoom steps; the same scale for both channels so they can be compared.
  static const _zoomSteps = [1, 2, 4, 8, 16, 32, 64];
  static int _zoomIndex = 3; // ×8; kept while the app is open
  bool _busy = false;

  Future<void> _toggleStream() async {
    final streaming = widget.status?.streaming ?? false;
    setState(() => _busy = true);
    try {
      if (streaming) {
        await widget.connection.stopStream();
      } else {
        widget.buffer.clear();
        await widget.connection.startStream();
      }
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final status = widget.status;
    final buffer = widget.buffer;
    final streaming = status?.streaming ?? false;
    final total = buffer.receivedFrames + buffer.lostFrames;
    final lostPercent = total == 0 ? 0.0 : 100 * buffer.lostFrames / total;

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (widget.studyCard != null) ...[widget.studyCard!, const SizedBox(height: 8)],
          ModeCard(connection: widget.connection, status: status, onError: widget.onError),
          const SizedBox(height: 8),
          Expanded(
            child: _ChannelView(
              title: 'Ambient mic (MK1 · left)',
              buffer: buffer,
              channel: buffer.left,
              color: scheme.primary,
              zoom: _zoomSteps[_zoomIndex],
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: _ChannelView(
              title: 'Body mic (MK2 · right)',
              buffer: buffer,
              channel: buffer.right,
              color: scheme.tertiary,
              zoom: _zoomSteps[_zoomIndex],
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Last 5 s · ±${(100 / _zoomSteps[_zoomIndex]).toStringAsFixed(_zoomIndex > 2 ? 1 : 0)} % full scale · '
            '${(buffer.receivedFrames / kStreamSampleRate).toStringAsFixed(0)} s received · '
            'lost ${lostPercent.toStringAsFixed(1)} %',
            textAlign: TextAlign.center,
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_busy || status == null) ? null : _toggleStream,
                  icon: Icon(streaming ? Icons.visibility_off : Icons.visibility),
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
                child: Text('×${_zoomSteps[_zoomIndex]}',
                    textAlign: TextAlign.center, style: Theme.of(context).textTheme.labelLarge),
              ),
              IconButton.outlined(
                tooltip: 'Zoom in',
                icon: const Icon(Icons.zoom_in),
                onPressed: _zoomIndex < _zoomSteps.length - 1 ? () => setState(() => _zoomIndex++) : null,
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _ChannelView extends StatelessWidget {
  final String title;
  final StereoRingBuffer buffer;
  final Int16List channel;
  final Color color;
  final int zoom;

  const _ChannelView({
    required this.title,
    required this.buffer,
    required this.channel,
    required this.color,
    required this.zoom,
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
                  painter: WaveformPainter(
                    buffer: buffer,
                    channel: channel,
                    color: color,
                    zoom: zoom,
                    version: buffer.version,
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
