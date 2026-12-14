import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';

import '../ble_audio_manager.dart';
import '../bs_events.dart';
import '../sd_playback.dart';
import '../theme.dart';

/// Analysis tab: pick a recording on the SD card, play it, and let the
/// board find the bowel sounds in it (signal features, no ML). The results
/// are shown on a chart: one row per type (with its count), each event at
/// the moment it happened, and the playback position. Tap an event or a
/// moment to play from there.
class AnalysisTab extends StatefulWidget {
  final BleAudioManager manager;
  final bool connected;

  /// True while this tab is on screen.
  final bool active;

  /// A recording chosen on the Recordings tab ("Analyse" button), and a
  /// number that changes with every such choice.
  final SdRecording? requested;
  final int requestId;

  const AnalysisTab({
    super.key,
    required this.manager,
    required this.connected,
    required this.active,
    this.requested,
    this.requestId = 0,
  });

  @override
  State<AnalysisTab> createState() => _AnalysisTabState();
}

/// Zoom: how much of the recording the chart shows (0 = all of it).
const List<int> _zoomMs = [0, 60000, 10000];
const List<String> _zoomNames = ['Whole', '1 min', '10 s'];

class _AnalysisTabState extends State<AnalysisTab> {
  BleAudioManager get _m => widget.manager;

  SdRecording? _file;
  bool _loadingList = false;
  String? _listError;

  // playback (one copy in memory: recordings are large)
  String? _loadedPath;
  Uint8List? _bytes;
  bool _copying = false;
  double _copyProgress = 0;
  String? _playError;
  final AudioPlayer _player = AudioPlayer();
  PlayerState _playerState = PlayerState.stopped;
  Duration _position = Duration.zero;

  // analysis on the board
  bool _analysing = false;
  int _anDoneMs = 0;
  int _anTotalMs = 0;
  int _anFound = 0;
  String? _anError;

  // chart
  int _zoom = 0;
  int _viewStartMs = 0;
  bool _showIgnored = false;
  BsEvent? _selected;

  final List<StreamSubscription<dynamic>> _subs = [];

  @override
  void initState() {
    super.initState();
    _subs.add(_player.onPlayerStateChanged.listen((s) {
      if (mounted) setState(() => _playerState = s);
    }));
    _subs.add(_player.onPositionChanged.listen((p) {
      if (!mounted) return;
      setState(() {
        _position = p;
        _follow(p.inMilliseconds);
      });
    }));
    _subs.add(_player.onPlayerComplete.listen((_) {
      if (mounted) setState(() => _position = Duration.zero);
    }));
    _subs.add(_m.deviceStateStream.listen((_) {
      if (mounted) setState(() {}); // recording / live sound on or off
    }));
    if (widget.requested != null) _select(widget.requested!);
    _maybeLoadList();
  }

  @override
  void didUpdateWidget(AnalysisTab old) {
    super.didUpdateWidget(old);
    final req = widget.requested;
    if (req != null && widget.requestId != old.requestId) _select(req);
    if (widget.connected && !old.connected) _listError = null;
    _maybeLoadList();
  }

  @override
  void dispose() {
    for (final s in _subs) {
      s.cancel();
    }
    _player.dispose();
    super.dispose();
  }

  void _maybeLoadList() {
    if (widget.active && widget.connected && _m.sdFiles == null && !_loadingList && _m.canControl) {
      _loadList();
    }
  }

  Future<void> _loadList() async {
    setState(() {
      _loadingList = true;
      _listError = null;
    });
    try {
      await _m.listRecordings();
    } catch (e) {
      if (mounted) setState(() => _listError = 'Could not read the SD card: $e');
    } finally {
      if (mounted) setState(() => _loadingList = false);
    }
  }

  // ── Recording, playback ──────────────────────────────────────────────────

  Future<void> _select(SdRecording rec) async {
    if (_file?.path == rec.path) return;
    await _player.stop();
    setState(() {
      _file = rec;
      _position = Duration.zero;
      _playError = null;
      _anError = null;
      _selected = null;
      _viewStartMs = 0;
    });
  }

  bool get _loaded => _file != null && _loadedPath == _file!.path && _bytes != null;

  /// Copies the recording over Bluetooth (once), then plays from [fromMs].
  Future<void> _play({int? fromMs}) async {
    final rec = _file;
    if (rec == null || _copying) return;
    if (_loaded) {
      if (fromMs != null) {
        await _player.seek(Duration(milliseconds: fromMs));
        if (_playerState != PlayerState.playing) await _player.resume();
      } else if (_playerState == PlayerState.playing) {
        await _player.pause();
      } else {
        await _player.resume();
      }
      return;
    }
    if (_analysing) return; // the board can't send while it analyses
    setState(() {
      _copying = true;
      _copyProgress = 0;
      _playError = null;
    });
    try {
      final bytes = await _m.downloadRecording(rec, onProgress: (got, total) {
        if (mounted) setState(() => _copyProgress = total > 0 ? got / total : 0);
      });
      if (!mounted || _file?.path != rec.path) return;
      _bytes = bytes;
      _loadedPath = rec.path;
      await _player.stop();
      await _player.play(await wavSource(bytes, rec.fileName));
      if (fromMs != null) await _player.seek(Duration(milliseconds: fromMs));
    } catch (e) {
      if (mounted) setState(() => _playError = e is DeviceException ? '$e' : 'Copy stopped: $e');
    } finally {
      if (mounted) setState(() => _copying = false);
    }
  }

  // ── Analysis ─────────────────────────────────────────────────────────────

  Future<void> _analyse() async {
    final rec = _file;
    if (rec == null || _analysing || _copying) return;
    setState(() {
      _analysing = true;
      _anDoneMs = 0;
      _anTotalMs = rec.duration.inMilliseconds;
      _anFound = 0;
      _anError = null;
      _selected = null;
    });
    try {
      await _m.analyzeRecording(
        rec,
        onProgress: (done, total) {
          if (mounted) {
            setState(() {
              _anDoneMs = done;
              _anTotalMs = total;
            });
          }
        },
        onEvent: (e) {
          if (e.kept && mounted) setState(() => _anFound++);
        },
      );
    } catch (e) {
      if (mounted) setState(() => _anError = e is DeviceException ? '$e' : 'Analysis stopped: $e');
    } finally {
      if (mounted) setState(() => _analysing = false);
    }
  }

  // ── Chart window ─────────────────────────────────────────────────────────

  int get _totalMs {
    final r = _result;
    if (r != null && r.totalMs > 0) return r.totalMs;
    return _file?.duration.inMilliseconds ?? 0;
  }

  int get _viewLenMs {
    final z = _zoomMs[_zoom];
    return (z == 0 || z >= _totalMs) ? (_totalMs > 0 ? _totalMs : 1) : z;
  }

  void _clampView() {
    final maxStart = (_totalMs - _viewLenMs).clamp(0, 1 << 31).toInt();
    _viewStartMs = _viewStartMs.clamp(0, maxStart).toInt();
  }

  /// Keeps the playback position in view while zoomed in.
  void _follow(int posMs) {
    if (_zoomMs[_zoom] == 0) return;
    final len = _viewLenMs;
    if (posMs < _viewStartMs || posMs > _viewStartMs + len) {
      _viewStartMs = posMs - len ~/ 10;
      _clampView();
    }
  }

  void _setZoom(int z) {
    setState(() {
      _zoom = z;
      final centre = _selected?.startMs ?? _position.inMilliseconds;
      _viewStartMs = centre - _viewLenMs ~/ 2;
      _clampView();
    });
  }

  BsFileResult? get _result => _file == null ? null : _m.bsFileResults[BleAudioManager.bsFileKey(_file!)];

  // ── UI ───────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    if (!widget.active) return const SizedBox.shrink();
    if (!widget.connected && _file == null) {
      return _centerMessage(Icons.insights, 'Connect the device on the Device tab to analyse its recordings.');
    }
    if (widget.connected && !_m.canControl) {
      return _centerMessage(Icons.system_update, 'Update the device firmware (↑ at the top) to analyse recordings.');
    }

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
      children: [
        _pickerCard(),
        if (_file != null) ...[
          const SizedBox(height: 12),
          _playerCard(),
          const SizedBox(height: 12),
          _resultsCard(),
        ],
      ],
    );
  }

  Widget _card({required Widget child}) => Container(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 14),
        decoration: BoxDecoration(
          color: context.cardColor,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: context.borderColor),
        ),
        child: child,
      );

  Widget _heading(String text) => Text(text,
      style: TextStyle(color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600));

  Widget _pickerCard() {
    final seen = <String>{};
    final files = (_m.sdFiles ?? const <SdRecording>[]).where((f) => seen.add(f.path)).toList();
    final value = files.any((f) => f.path == _file?.path) ? _file!.path : null;

    return _card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: _heading('RECORDING')),
              IconButton(
                tooltip: 'Read the SD card again',
                visualDensity: VisualDensity.compact,
                onPressed: (_loadingList || !widget.connected) ? null : _loadList,
                icon: _loadingList
                    ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                    : Icon(Icons.refresh, color: context.mutedText, size: 20),
              ),
            ],
          ),
          if (files.isEmpty)
            Text(
              _loadingList
                  ? 'Reading the SD card…'
                  : (_listError ?? (_m.sdFiles == null ? 'Connect the device to see its recordings.' : 'No recordings on the card yet.')),
              style: TextStyle(color: _listError != null ? context.warnColor : context.mutedText, fontSize: 13),
            )
          else
            DropdownButton<String>(
              isExpanded: true,
              value: value,
              hint: Text('Choose a recording', style: TextStyle(color: context.mutedText)),
              items: [
                for (final f in files)
                  DropdownMenuItem(
                    value: f.path,
                    child: Text(
                      '${f.recordedAt != null ? _fmtDate(f.recordedAt!) : f.fileName}  ·  ${_fmtDur(f.duration)}',
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: (_analysing || _copying)
                  ? null
                  : (p) {
                      final f = files.firstWhere((x) => x.path == p);
                      _select(f);
                    },
            ),
          if (_file != null)
            Text(
              '${_file!.fileName} · ${_fmtDur(_file!.duration)} · ${_fmtSize(_file!.sizeBytes)}',
              style: TextStyle(color: context.faintText, fontSize: 12),
            ),
        ],
      ),
    );
  }

  Widget _playerCard() {
    final playing = _playerState == PlayerState.playing && _loaded;
    final total = _file!.duration.inMilliseconds;
    final pos = _position.inMilliseconds.clamp(0, total > 0 ? total : 1).toInt();
    final canPlay = !_copying && (_loaded || (widget.connected && !_analysing && !_m.isRecording));

    return _card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _heading('LISTEN'),
          Row(
            children: [
              IconButton(
                tooltip: playing ? 'Pause' : 'Play',
                iconSize: 40,
                onPressed: canPlay ? () => _play() : null,
                icon: Icon(playing ? Icons.pause_circle_filled : Icons.play_circle_fill,
                    color: canPlay ? context.okColor : context.faintText),
              ),
              Text(_fmtMs(pos), style: TextStyle(color: context.mutedText, fontSize: 12)),
              Expanded(
                child: Slider(
                  value: pos.toDouble(),
                  max: (total > 0 ? total : 1).toDouble(),
                  activeColor: context.okColor,
                  onChanged: _loaded ? (v) => _player.seek(Duration(milliseconds: v.round())) : null,
                ),
              ),
              Text(_fmtMs(total), style: TextStyle(color: context.mutedText, fontSize: 12)),
            ],
          ),
          if (_copying) ...[
            LinearProgressIndicator(value: _copyProgress, color: context.okColor),
            const SizedBox(height: 4),
            Text('Copying the recording from the device to play it… ${(_copyProgress * 100).round()} %',
                style: TextStyle(color: context.okColor, fontSize: 12)),
          ] else if (!_loaded)
            Text(
              _analysing
                  ? 'Play is available when the analysis has finished.'
                  : _m.isRecording
                      ? 'Stop the recording to copy and play files.'
                      : 'Play copies the recording from the device first (a few MB per minute).',
              style: TextStyle(color: context.faintText, fontSize: 12),
            ),
          if (_playError != null) Text(_playError!, style: TextStyle(color: context.warnColor, fontSize: 12)),
        ],
      ),
    );
  }

  Widget _resultsCard() {
    final r = _result;
    final micsOn = _m.isRecording || _m.isStreaming;
    final canAnalyse = widget.connected && !micsOn && !_analysing && !_copying;

    return _card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _heading('BOWEL SOUNDS'),
          const SizedBox(height: 6),
          if (_analysing) ...[
            Row(
              children: [
                Expanded(
                  child: LinearProgressIndicator(
                    value: _anTotalMs > 0 ? (_anDoneMs / _anTotalMs).clamp(0.0, 1.0).toDouble() : null,
                    color: context.okColor,
                  ),
                ),
                TextButton(onPressed: _m.cancelAnalysis, child: const Text('Stop')),
              ],
            ),
            Text(
              'The device is finding bowel sounds… ${_fmtMs(_anDoneMs)} / ${_fmtMs(_anTotalMs)} · $_anFound found',
              style: TextStyle(color: context.okColor, fontSize: 12),
            ),
          ] else
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                onPressed: canAnalyse ? _analyse : null,
                icon: const Icon(Icons.insights, size: 18),
                label: Text(r == null ? 'Find bowel sounds' : 'Analyse again'),
              ),
            ),
          if (!_analysing && micsOn)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('Stop recording and live sound to analyse (the board uses one classifier).',
                  style: TextStyle(color: context.faintText, fontSize: 12)),
            ),
          if (_anError != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(_anError!, style: TextStyle(color: context.warnColor, fontSize: 12)),
            ),
          if (r != null && !_analysing) ..._results(r),
        ],
      ),
    );
  }

  List<Widget> _results(BsFileResult r) {
    final perMin = r.perMinute;
    final posMs = _loaded ? _position.inMilliseconds : null;
    final ignored = r.events.length - r.keptEvents.length;
    _clampView();

    return [
      const SizedBox(height: 12),
      Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Text('${r.kept}',
              style: TextStyle(color: context.textColor, fontSize: 30, fontWeight: FontWeight.w700, height: 1)),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              'bowel sound${r.kept == 1 ? '' : 's'}'
              '${perMin != null ? '  ·  ${perMin.toStringAsFixed(perMin < 10 ? 1 : 0)} per minute' : ''}',
              style: TextStyle(color: context.mutedText, fontSize: 14),
            ),
          ),
          IconButton(
            tooltip: 'What do the types mean?',
            visualDensity: VisualDensity.compact,
            onPressed: _showTypes,
            icon: Icon(Icons.info_outline, color: context.faintText, size: 20),
          ),
        ],
      ),
      const SizedBox(height: 10),
      Row(
        children: [
          for (var z = 0; z < _zoomMs.length; z++)
            Padding(
              padding: const EdgeInsets.only(right: 6),
              child: ChoiceChip(
                label: Text(_zoomNames[z]),
                selected: _zoom == z,
                onSelected: (_) => _setZoom(z),
                visualDensity: VisualDensity.compact,
              ),
            ),
          const Spacer(),
          if (ignored > 0)
            FilterChip(
              label: Text('Ignored $ignored'),
              selected: _showIgnored,
              onSelected: (v) => setState(() => _showIgnored = v),
              visualDensity: VisualDensity.compact,
            ),
        ],
      ),
      const SizedBox(height: 10),
      _EventChart(
        result: r,
        viewStartMs: _viewStartMs,
        viewLenMs: _viewLenMs,
        positionMs: posMs,
        showIgnored: _showIgnored,
        selected: _selected,
        textColor: context.textColor,
        mutedColor: context.mutedText,
        faintColor: context.faintText,
        gridColor: context.borderColor,
        stripeColor: context.colors.surfaceContainerLowest,
        bubbleColor: context.colors.inverseSurface,
        bubbleText: context.colors.onInverseSurface,
        onTapTime: (ms) {
          setState(() => _selected = null);
          _play(fromMs: ms);
        },
        onTapEvent: (e) {
          setState(() => _selected = e);
          _play(fromMs: e.startMs);
        },
        onPan: (dMs) => setState(() {
          _viewStartMs -= dMs;
          _clampView();
        }),
      ),
      const SizedBox(height: 6),
      Text(
        'Tap an event to see it and play from there; tap anywhere else to play from that moment'
        '${_zoom > 0 ? '. Drag sideways to move along.' : '. Zoom in to separate events that are close together.'}',
        style: TextStyle(color: context.faintText, fontSize: 11),
      ),
    ];
  }

  void _showTypes() {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: context.colors.surfaceContainerHighest,
        title: Text('Bowel-sound types', style: TextStyle(color: context.textColor, fontSize: 17)),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var t = 0; t < kBsTypes.length; t++)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Container(
                        width: 12,
                        height: 12,
                        margin: const EdgeInsets.only(top: 3, right: 10),
                        decoration: BoxDecoration(color: kBsColors[t], shape: BoxShape.circle),
                      ),
                      Expanded(
                        child: Text.rich(TextSpan(children: [
                          TextSpan(
                              text: '${kBsTypeNames[kBsTypes[t]]} (${kBsTypes[t]})\n',
                              style: TextStyle(color: context.textColor, fontWeight: FontWeight.w600, fontSize: 13)),
                          TextSpan(
                              text: _typeHelp[t],
                              style: TextStyle(color: context.mutedText, fontSize: 12, height: 1.3)),
                        ])),
                      ),
                    ],
                  ),
                ),
              Text(
                'Ignored: sounds that were loud on the outside microphone, clicks such as tapping or '
                'typing, and sounds longer than 6 s (movement). Classification follows Du et al., '
                'Sensors 2018, using signal features only.',
                style: TextStyle(color: context.faintText, fontSize: 12, height: 1.3),
              ),
            ],
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('OK'))],
      ),
    );
  }

  static const List<String> _typeHelp = [
    'One short pulse (up to 60 ms), alone. The most common bowel sound.',
    'A quick train of short pulses with short silences between them.',
    'A continuous rumbling noise, 200 ms or longer, without a tone.',
    'A whistling sound with a clear tone (harmonics of 150-400 Hz).',
    'One event that mixes the types above, e.g. rumbling then a tone.',
    'Continuous but short (60-200 ms): between a burst and a rumble.',
  ];

  Widget _centerMessage(IconData icon, String text) => Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, color: context.faintText, size: 48),
              const SizedBox(height: 12),
              Text(text, textAlign: TextAlign.center, style: TextStyle(color: context.mutedText, fontSize: 14)),
            ],
          ),
        ),
      );

  static String _fmtMs(int ms) => _fmtDur(Duration(milliseconds: ms));

  static String _fmtDur(Duration d) {
    final h = d.inHours;
    final m = (d.inMinutes % 60).toString().padLeft(h > 0 ? 2 : 1, '0');
    final s = (d.inSeconds % 60).toString().padLeft(2, '0');
    return h > 0 ? '$h:$m:$s' : '$m:$s';
  }

  static String _fmtSize(int bytes) {
    if (bytes >= 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(bytes / 1024).ceil()} KB';
  }

  static String _fmtDate(DateTime t) {
    String two(int v) => v.toString().padLeft(2, '0');
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return '${t.day} ${months[t.month - 1]} ${t.year}, ${two(t.hour)}:${two(t.minute)}:${two(t.second)}';
  }
}

// ── Event chart ──────────────────────────────────────────────────────────────

const double _labelW = 64;   // type and count
const double _topH = 26;     // label of the chosen event / playback time
const double _rowH = 32;
const double _axisH = 24;

/// m:ss.s, e.g. 1:02.4
String _fmtMsPrecise(int ms) {
  final m = ms ~/ 60000;
  final s = (ms % 60000) / 1000;
  return '$m:${s.toStringAsFixed(1).padLeft(4, '0')}';
}

/// One row per type, labelled with its count, time along the bottom. Each
/// event sits at the moment it happened: a dot for a short one, a bar as
/// long as the event for a longer one. A line marks the playback position;
/// the chosen event gets a label with its name, time and length.
class _EventChart extends StatelessWidget {
  final BsFileResult result;
  final int viewStartMs;
  final int viewLenMs;
  final int? positionMs;
  final bool showIgnored;
  final BsEvent? selected;
  final Color textColor, mutedColor, faintColor, gridColor, stripeColor, bubbleColor, bubbleText;
  final void Function(int ms) onTapTime;
  final void Function(BsEvent e) onTapEvent;
  final void Function(int deltaMs) onPan;

  const _EventChart({
    required this.result,
    required this.viewStartMs,
    required this.viewLenMs,
    required this.positionMs,
    required this.showIgnored,
    required this.selected,
    required this.textColor,
    required this.mutedColor,
    required this.faintColor,
    required this.gridColor,
    required this.stripeColor,
    required this.bubbleColor,
    required this.bubbleText,
    required this.onTapTime,
    required this.onTapEvent,
    required this.onPan,
  });

  int get rows => kBsTypes.length + (showIgnored ? 1 : 0);

  static int rowOf(BsEvent e) => e.kept ? e.type : kBsTypes.length;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, box) {
      final w = box.maxWidth;
      final plotW = w - _labelW - 6;
      double xOf(int ms) => _labelW + (ms - viewStartMs) / viewLenMs * plotW;

      return GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTapUp: (d) {
          final p = d.localPosition;
          if (p.dx < _labelW) return;
          // the nearest event within 14 px, preferring the tapped row
          final row = ((p.dy - _topH) / _rowH).floor();
          BsEvent? best;
          var bestD = 14.0;
          for (final e in result.events) {
            if (!e.kept && !showIgnored) continue;
            final x0 = xOf(e.startMs), x1 = xOf(e.startMs + e.durationMs);
            final dx = p.dx < x0 ? x0 - p.dx : (p.dx > x1 ? p.dx - x1 : 0.0);
            final cy = _topH + rowOf(e) * _rowH + _rowH / 2;
            final dy = (p.dy - cy).abs();
            final d = dx + (rowOf(e) == row ? 0 : dy);
            if (d < bestD) {
              bestD = d;
              best = e;
            }
          }
          if (best != null) {
            onTapEvent(best);
          } else {
            final ms = viewStartMs + ((p.dx - _labelW) / plotW * viewLenMs).round();
            onTapTime(ms.clamp(0, result.totalMs).toInt());
          }
        },
        onHorizontalDragUpdate: (d) => onPan((d.delta.dx / plotW * viewLenMs).round()),
        child: SizedBox(
          width: w,
          height: _topH + rows * _rowH + _axisH,
          child: CustomPaint(painter: _EventChartPainter(this)),
        ),
      );
    });
  }
}

class _EventChartPainter extends CustomPainter {
  final _EventChart c;

  _EventChartPainter(this.c);

  static const List<int> _steps = [
    1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 900000, 1800000, 3600000
  ];

  @override
  void paint(Canvas canvas, Size size) {
    final rows = c.rows;
    final plotW = size.width - _labelW - 6;
    final top = _topH;
    final bottom = top + rows * _rowH;
    final ignoredCount = c.result.events.length - c.result.keptEvents.length;
    double xOf(int ms) => _labelW + (ms - c.viewStartMs) / c.viewLenMs * plotW;

    // rows: stripe, type code and count on the left
    for (var r = 0; r < rows; r++) {
      final y = top + r * _rowH;
      if (r.isEven) {
        canvas.drawRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(_labelW, y, plotW, _rowH), const Radius.circular(4)),
            Paint()..color = c.stripeColor);
      }
      final isIgnored = r == kBsTypes.length;
      final count = isIgnored ? ignoredCount : c.result.keptByType[r];
      final color = isIgnored ? c.mutedColor : (count == 0 ? c.faintColor : kBsColors[r]);
      if (!isIgnored) {
        canvas.drawCircle(Offset(6, y + _rowH / 2), 4, Paint()..color = color);
      }
      _text(canvas, isIgnored ? 'Ignored' : kBsTypes[r], Offset(isIgnored ? 0 : 14, y + _rowH / 2),
          color: color, size: isIgnored ? 11 : 13, bold: !isIgnored, centreY: true);
      _text(canvas, '$count', Offset(_labelW - 8, y + _rowH / 2),
          color: count == 0 ? c.faintColor : c.textColor, size: 12, centreY: true, alignRight: true);
    }

    // time grid: at most 8 labelled ticks, in m:ss
    final step = _steps.firstWhere((s) => c.viewLenMs / s <= 8, orElse: () => _steps.last);
    final grid = Paint()
      ..color = c.gridColor
      ..strokeWidth = 1;
    var t = (c.viewStartMs ~/ step) * step;
    if (t < c.viewStartMs) t += step;
    for (; t <= c.viewStartMs + c.viewLenMs; t += step) {
      final x = xOf(t);
      canvas.drawLine(Offset(x, top), Offset(x, bottom + 4), grid);
      _text(canvas, _label(t), Offset(x, bottom + 6), color: c.mutedColor, size: 11, centreX: true);
    }
    canvas.drawLine(Offset(_labelW, bottom), Offset(_labelW + plotW, bottom), grid);

    // events
    canvas.save();
    canvas.clipRect(Rect.fromLTWH(_labelW - 7, top, plotW + 14, rows * _rowH));
    Offset? selAt;
    for (final e in c.result.events) {
      if (!e.kept && !c.showIgnored) continue;
      if (e.startMs + e.durationMs < c.viewStartMs || e.startMs > c.viewStartMs + c.viewLenMs) continue;
      final cy = top + _EventChart.rowOf(e) * _rowH + _rowH / 2;
      final x0 = xOf(e.startMs);
      final wpx = e.durationMs / c.viewLenMs * plotW;
      final color = e.kept ? kBsColors[e.type] : c.faintColor;
      final paint = Paint()..color = color;
      final Offset at;
      if (wpx >= 10) {
        canvas.drawRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(x0, cy - 7, wpx, 14), const Radius.circular(7)), paint);
        at = Offset(x0 + wpx / 2, cy);
      } else {
        at = Offset(x0 + wpx / 2, cy);
        canvas.drawCircle(at, e.kept ? 6 : 4, paint);
      }
      if (identical(e, c.selected)) selAt = at;
    }
    canvas.restore();

    // playback position
    final pos = c.positionMs;
    final posIn = pos != null && pos >= c.viewStartMs && pos <= c.viewStartMs + c.viewLenMs;
    if (posIn) {
      final x = xOf(pos!);
      canvas.drawLine(
          Offset(x, top),
          Offset(x, bottom),
          Paint()
            ..color = c.textColor
            ..strokeWidth = 2);
    }

    // label on top: the chosen event, else the playback time
    final sel = c.selected;
    if (sel != null && selAt != null) {
      canvas.drawCircle(
          selAt,
          10,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 2.5
            ..color = c.textColor);
      final name = sel.kept ? (kBsTypeNames[sel.typeCode] ?? sel.typeCode) : 'Ignored (${sel.rejectName})';
      final details = [
        _fmtMsPrecise(sel.startMs),
        '${sel.durationMs} ms',
        if (sel.pulses > 1) '${sel.pulses} pulses',
        if (sel.kept && sel.type == 3 && sel.f0Hz > 0) '${sel.f0Hz} Hz',
      ].join(' · ');
      _bubble(canvas, size, '$name  ·  $details', selAt.dx, sel.kept ? kBsColors[sel.type] : c.bubbleColor,
          lineTo: selAt.dy - 10);
    } else if (posIn) {
      _bubble(canvas, size, _fmtMsPrecise(pos!), xOf(pos), c.bubbleColor);
    }
  }

  /// A rounded label in the top strip, centred on x where it fits.
  void _bubble(Canvas canvas, Size size, String text, double x, Color bg, {double? lineTo}) {
    final dark = bg.computeLuminance() < 0.5;
    final tp = TextPainter(
      text: TextSpan(
          text: text,
          style: TextStyle(
              color: bg == c.bubbleColor ? c.bubbleText : (dark ? Colors.white : Colors.black),
              fontSize: 12,
              fontWeight: FontWeight.w600)),
      textDirection: TextDirection.ltr,
      maxLines: 1,
      ellipsis: '…',
    )..layout(maxWidth: size.width - 16);
    final w = tp.width + 14, h = tp.height + 6;
    final left = (x - w / 2).clamp(0.0, size.width - w).toDouble();
    if (lineTo != null) {
      canvas.drawLine(
          Offset(x, h),
          Offset(x, lineTo),
          Paint()
            ..color = bg
            ..strokeWidth = 2);
    }
    canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(left, 0, w, h), Radius.circular(h / 2)),
        Paint()..color = bg);
    tp.paint(canvas, Offset(left + 7, 3));
  }

  /// 0:12, 1:30, 1:02:00 ...
  static String _label(int ms) {
    final s = ms ~/ 1000;
    final h = s ~/ 3600, m = (s % 3600) ~/ 60, ss = s % 60;
    if (h > 0) return '$h:${m.toString().padLeft(2, '0')}:${ss.toString().padLeft(2, '0')}';
    return '$m:${ss.toString().padLeft(2, '0')}';
  }

  void _text(Canvas canvas, String s, Offset at,
      {required Color color,
      double size = 11,
      bool bold = false,
      bool centreX = false,
      bool centreY = false,
      bool alignRight = false}) {
    final tp = TextPainter(
      text: TextSpan(
          text: s, style: TextStyle(color: color, fontSize: size, fontWeight: bold ? FontWeight.w700 : null)),
      textDirection: TextDirection.ltr,
    )..layout();
    final dx = alignRight ? at.dx - tp.width : at.dx - (centreX ? tp.width / 2 : 0);
    tp.paint(canvas, Offset(dx, at.dy - (centreY ? tp.height / 2 : 0)));
  }

  @override
  bool shouldRepaint(_EventChartPainter old) => true;
}
