import 'package:flutter/material.dart';

import 'imu.dart';
import 'opengut_ble.dart';

/// Seconds of IMU data on screen.
const double kImuWindowSeconds = 10;

/// Live accelerometer and gyroscope view, plus the IMU's state and calibration.
class ImuTab extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final ImuStatus? imuStatus;
  final ImuBuffer buffer;
  final void Function(Object error) onError;

  const ImuTab({
    super.key,
    required this.connection,
    required this.status,
    required this.imuStatus,
    required this.buffer,
    required this.onError,
  });

  @override
  State<ImuTab> createState() => _ImuTabState();
}

class _ImuTabState extends State<ImuTab> {
  // Fixed full-scale steps (± value at the plot edge). Kept while the app is open.
  static const _accelSteps = [8.0, 4.0, 2.0, 1.0, 0.5, 0.2, 0.1, 0.05];
  static const _gyroSteps = [1000.0, 500.0, 250.0, 100.0, 50.0, 20.0, 10.0, 5.0];
  static int _accelZoom = 2; // ±2 g
  static int _gyroZoom = 3; // ±100 °/s
  static bool _gravityRemoved = false;

  bool _busy = false;
  // Zero: the mean of the last second, subtracted from the plot (counts).
  List<double>? _accelZero;
  List<double>? _gyroZero;

  Future<void> _toggleLive() async {
    final live = widget.imuStatus?.liveUser ?? false;
    setState(() => _busy = true);
    try {
      if (live) {
        await widget.connection.stopImuLive();
      } else {
        widget.buffer.clear();
        _accelZero = null;
        _gyroZero = null;
        await widget.connection.startImuLive();
      }
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _toggleZero() {
    setState(() {
      if (_accelZero != null || _gyroZero != null) {
        _accelZero = null;
        _gyroZero = null;
      } else {
        final accel = _gravityRemoved ? widget.buffer.linearAccel : widget.buffer.accel;
        _accelZero = accel.mean(1.0);
        _gyroZero = widget.buffer.gyro.mean(1.0);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final imu = widget.imuStatus;
    final buffer = widget.buffer;
    final theme = Theme.of(context);
    final live = imu?.liveUser ?? false;
    final usable = imu != null && imu.state != ImuState.absent && imu.state != ImuState.error;
    final accelRange = (imu?.accelRangeG ?? 0) > 0 ? imu!.accelRangeG : 4;
    final gyroRange = (imu?.gyroRangeDps ?? 0) > 0 ? imu!.gyroRangeDps : 250;
    final zeroed = _accelZero != null || _gyroZero != null;
    final accelTrace = _gravityRemoved ? buffer.linearAccel : buffer.accel;

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _ImuStatusCard(status: imu, boardStatus: widget.status),
          const SizedBox(height: 8),
          Expanded(
            child: _PlotCard(
              title: _gravityRemoved ? 'Acceleration, gravity removed' : 'Acceleration',
              unit: 'g',
              trace: accelTrace,
              countsToUnit: accelRange / 32768.0,
              fullScale: _accelSteps[_accelZoom],
              zero: _accelZero,
              version: buffer.version,
              onZoomIn: _accelZoom < _accelSteps.length - 1 ? () => setState(() => _accelZoom++) : null,
              onZoomOut: _accelZoom > 0 ? () => setState(() => _accelZoom--) : null,
              extra: IconButton(
                tooltip: _gravityRemoved ? 'Show with gravity' : 'Remove gravity',
                visualDensity: VisualDensity.compact,
                isSelected: _gravityRemoved,
                icon: const Icon(Icons.public_off),
                onPressed: () => setState(() {
                  _gravityRemoved = !_gravityRemoved;
                  _accelZero = null;
                }),
              ),
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: _PlotCard(
              title: 'Rotation rate',
              unit: '°/s',
              trace: buffer.gyro,
              countsToUnit: gyroRange / 32768.0,
              fullScale: _gyroSteps[_gyroZoom],
              zero: _gyroZero,
              version: buffer.version,
              onZoomIn: _gyroZoom < _gyroSteps.length - 1 ? () => setState(() => _gyroZoom++) : null,
              onZoomOut: _gyroZoom > 0 ? () => setState(() => _gyroZoom--) : null,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Last ${kImuWindowSeconds.toStringAsFixed(0)} s · ${buffer.receivedRecords} records · '
            'lost ${buffer.lostPackets} packets'
            '${buffer.lastMotion != null ? ' · ${buffer.lastMotion}' : ''}'
            '${zeroed ? ' · zeroed' : ''}',
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_busy || !usable) ? null : _toggleLive,
                  icon: Icon(live ? Icons.visibility_off : Icons.visibility),
                  label: Text(live ? 'Stop IMU view' : 'Start IMU view'),
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton.icon(
                onPressed: (accelTrace.length == 0 && buffer.gyro.length == 0) ? null : _toggleZero,
                icon: Icon(zeroed ? Icons.exposure_zero : Icons.center_focus_strong),
                label: Text(zeroed ? 'Unzero' : 'Zero'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _ImuStatusCard extends StatelessWidget {
  final ImuStatus? status;
  final OpenGutStatus? boardStatus;

  const _ImuStatusCard({required this.status, required this.boardStatus});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = status;
    final small = theme.textTheme.bodySmall;
    final lines = <Widget>[];

    if (s == null) {
      lines.add(Text('Waiting for the IMU status…', style: small));
    } else if (s.state == ImuState.absent) {
      lines.add(Text('The IMU is off. Set "imu": true in config.json, or this board has no IMU.', style: small));
    } else if (s.state == ImuState.error) {
      lines.add(Text(
        'IMU failed at ${s.stageName} (result ${s.lastResult}, sensor error 0x'
        '${s.sensorError.toRadixString(16).padLeft(2, '0').toUpperCase()}). Recordings have no IMU file.',
        style: small?.copyWith(color: theme.colorScheme.error),
      ));
    } else {
      final streaming = s.state == ImuState.streaming;
      lines.add(Text(
        streaming
            ? 'Accel ${s.accelRateHz.toStringAsFixed(0)} Hz ±${s.accelRangeG} g · '
                'gyro ${s.gyroRateHz.toStringAsFixed(0)} Hz ±${s.gyroRangeDps} °/s'
            : 'BHI360 kernel ${s.kernelVersion} · not streaming',
        style: small,
      ));
      lines.add(Text(
        'Calibration: ${s.calibrationText} · accuracy ${s.accuracyAccel}/3, ${s.accuracyGyro}/3'
        '${s.selfTestRun ? ' · self-test ${s.selfTestPassed ? 'pass' : 'FAIL'}' : ''}',
        style: small,
      ));
      if (s.logOpen) {
        lines.add(Text(
          'Recording IMU: ${s.logRecords} rows, ${s.logDropped} dropped',
          style: small?.copyWith(
            color: s.logDropped > 0 ? theme.colorScheme.error : theme.colorScheme.primary,
            fontWeight: FontWeight.w600,
          ),
        ));
      } else if (boardStatus?.recording ?? false) {
        lines.add(Text('Recording without an IMU file',
            style: small?.copyWith(color: theme.colorScheme.error)));
      }
    }

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Text('IMU (BHI360)', style: theme.textTheme.titleSmall),
                const Spacer(),
                if (s != null) _StateChip(status: s),
              ],
            ),
            const SizedBox(height: 4),
            ...lines,
          ],
        ),
      ),
    );
  }
}

class _StateChip extends StatelessWidget {
  final ImuStatus status;
  const _StateChip({required this.status});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final (bg, fg) = switch (status.state) {
      ImuState.error => (scheme.errorContainer, scheme.onErrorContainer),
      ImuState.streaming => (scheme.primaryContainer, scheme.onPrimaryContainer),
      _ => (scheme.surfaceContainerHighest, scheme.onSurfaceVariant),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(8)),
      child: Text(status.state.label, style: Theme.of(context).textTheme.labelMedium?.copyWith(color: fg)),
    );
  }
}

/// Axis colours, the usual x red, y green, z blue, tuned for light and dark themes.
const _axisColors = [Color(0xFFE5484D), Color(0xFF30A46C), Color(0xFF3E83F8)];

class _PlotCard extends StatelessWidget {
  final String title;
  final String unit;
  final ImuTrace trace;
  final double countsToUnit;
  final double fullScale;
  final List<double>? zero;
  final int version;
  final VoidCallback? onZoomIn;
  final VoidCallback? onZoomOut;
  final Widget? extra;

  const _PlotCard({
    required this.title,
    required this.unit,
    required this.trace,
    required this.countsToUnit,
    required this.fullScale,
    required this.zero,
    required this.version,
    required this.onZoomIn,
    required this.onZoomOut,
    this.extra,
  });

  String _format(double v) {
    final digits = fullScale >= 100 ? 0 : (fullScale >= 1 ? 2 : 3);
    return v.toStringAsFixed(digits);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final values = <double>[];
    if (trace.length > 0) {
      final k = trace.indexOf(trace.length - 1);
      final raw = [trace.x[k], trace.y[k], trace.z[k]];
      for (var a = 0; a < 3; a++) {
        values.add((raw[a] - (zero?[a] ?? 0)) * countsToUnit);
      }
    }

    return Card(
      clipBehavior: Clip.antiAlias,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(8, 4, 4, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(child: Text(title, style: theme.textTheme.labelLarge)),
                ?extra,
                IconButton(
                  tooltip: 'Zoom out',
                  visualDensity: VisualDensity.compact,
                  icon: const Icon(Icons.zoom_out),
                  onPressed: onZoomOut,
                ),
                IconButton(
                  tooltip: 'Zoom in',
                  visualDensity: VisualDensity.compact,
                  icon: const Icon(Icons.zoom_in),
                  onPressed: onZoomIn,
                ),
              ],
            ),
            Row(
              children: [
                for (var a = 0; a < 3; a++)
                  Padding(
                    padding: const EdgeInsets.only(right: 12),
                    child: Text(
                      '${'xyz'[a]} ${values.isEmpty ? '–' : _format(values[a])}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: _axisColors[a],
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                const Spacer(),
                Text('±${_format(fullScale)} $unit', style: theme.textTheme.bodySmall),
                const SizedBox(width: 4),
              ],
            ),
            const SizedBox(height: 2),
            Expanded(
              child: RepaintBoundary(
                child: CustomPaint(
                  size: Size.infinite,
                  painter: ImuPlotPainter(
                    trace: trace,
                    countsPerEdge: fullScale / countsToUnit,
                    zero: zero,
                    gridColor: theme.colorScheme.outlineVariant,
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

/// Three axes against the BHI360 time, newest sample at the right edge, fixed scale.
class ImuPlotPainter extends CustomPainter {
  final ImuTrace trace;
  final double countsPerEdge; // counts at the top/bottom edge
  final List<double>? zero;
  final Color gridColor;
  final int version;

  ImuPlotPainter({
    required this.trace,
    required this.countsPerEdge,
    required this.zero,
    required this.gridColor,
    required this.version,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final mid = size.height / 2;
    final grid = Paint()
      ..color = gridColor
      ..strokeWidth = 1;
    canvas.drawLine(Offset(0, mid), Offset(size.width, mid), grid);
    for (var s = 1; s < kImuWindowSeconds; s++) {
      final x = size.width * s / kImuWindowSeconds;
      canvas.drawLine(Offset(x, mid - 3), Offset(x, mid + 3), grid);
    }
    if (trace.length < 2) return;

    final windowTicks = kImuWindowSeconds * kImuTicksPerSecond;
    final scale = mid / countsPerEdge;
    // Break the line where samples are missing (more than 0.25 s apart).
    const gapTicks = kImuTicksPerSecond ~/ 4;
    final axes = [trace.x, trace.y, trace.z];

    var first = trace.length - 1;
    while (first > 0 && trace.age(first - 1) <= windowTicks) {
      first--;
    }

    for (var a = 0; a < 3; a++) {
      final path = Path();
      final offset = zero?[a] ?? 0;
      int? previousAge;
      for (var i = first; i < trace.length; i++) {
        final age = trace.age(i);
        final x = size.width * (1 - age / windowTicks);
        final y = (mid - (axes[a][trace.indexOf(i)] - offset) * scale).clamp(0.0, size.height);
        if (previousAge == null || previousAge - age > gapTicks) {
          path.moveTo(x, y);
        } else {
          path.lineTo(x, y);
        }
        previousAge = age;
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = _axisColors[a]
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.4,
      );
    }
  }

  @override
  bool shouldRepaint(ImuPlotPainter old) =>
      old.version != version || old.countsPerEdge != countsPerEdge || old.zero != zero;
}
