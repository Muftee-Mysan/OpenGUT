import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import 'live_tab.dart';
import 'opengut_ble.dart';
import 'phone_stream.dart';

/// WAV files on the board's SD card: pick one and play it to the actuator.
class PlaybackTab extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final void Function(Object error) onError;

  const PlaybackTab({super.key, required this.connection, required this.status, required this.onError});

  @override
  State<PlaybackTab> createState() => _PlaybackTabState();
}

class _PlaybackTabState extends State<PlaybackTab> {
  List<SdFile>? _files;
  bool _loading = false;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() => _loading = true);
    try {
      final files = await widget.connection.listFiles();
      if (mounted) setState(() => _files = files);
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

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

  Future<void> _play(SdFile file) => _run(() async {
        await widget.connection.selectFile(file.name);
        await widget.connection.selectMode(BoardMode.playback);
        await widget.connection.startMode();
      });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = widget.status;
    final running = status?.modeRunning ?? false;
    final phoneStreaming = status?.phoneStream ?? false;
    final playing = running && status?.mode == BoardMode.playback && !phoneStreaming;
    final selected = status?.playbackFile ?? '';
    final files = _files;

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(playing ? 'Playing to the actuator' : 'Selected SD file', style: theme.textTheme.labelLarge),
                  const SizedBox(height: 4),
                  Text(
                    selected.isEmpty ? 'None' : SdFile(selected, 0).displayName,
                    style: theme.textTheme.titleMedium,
                  ),
                  if (playing) ...[
                    const SizedBox(height: 8),
                    LinearProgressIndicator(value: status!.playbackProgress),
                    const SizedBox(height: 4),
                    Text(formatElapsed(status.modeElapsedMs), style: theme.textTheme.bodySmall),
                  ],
                  const SizedBox(height: 8),
                  if (playing)
                    FilledButton.tonalIcon(
                      onPressed: _busy ? null : () => _run(widget.connection.stopMode),
                      icon: const Icon(Icons.stop),
                      label: const Text('Stop playback'),
                    )
                  else if (running && !phoneStreaming)
                    Text(
                      '${status!.modeName} is running. Stop it on the Live tab to play a file.',
                      style: theme.textTheme.bodySmall,
                      textAlign: TextAlign.center,
                    ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 8),
          PhoneStreamCard(connection: widget.connection, status: status, onError: widget.onError),
          const SizedBox(height: 8),
          Row(
            children: [
              Text('SD card', style: theme.textTheme.titleSmall),
              const Spacer(),
              IconButton(
                tooltip: 'Refresh',
                onPressed: _loading ? null : _refresh,
                icon: _loading
                    ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.refresh),
              ),
            ],
          ),
          Expanded(
            child: files == null
                ? const SizedBox.shrink()
                : files.isEmpty
                    ? Center(child: Text('No .wav files on the SD card.', style: theme.textTheme.bodyMedium))
                    : RefreshIndicator(
                        onRefresh: _refresh,
                        child: ListView.builder(
                          itemCount: files.length,
                          itemBuilder: (context, i) {
                            final file = files[i];
                            final isSelected = file.name == selected;
                            return Card(
                              child: ListTile(
                                leading: Icon(isSelected
                                    ? Icons.radio_button_checked
                                    : (file.isRecording ? Icons.mic : Icons.audio_file)),
                                title: Text(file.displayName),
                                subtitle: Text(file.isRecording ? 'Recording · ${file.sizeLabel}' : file.sizeLabel),
                                selected: isSelected,
                                enabled: !running && !_busy,
                                onTap: () => _run(() => widget.connection.selectFile(file.name)),
                                trailing: IconButton(
                                  tooltip: 'Play',
                                  icon: const Icon(Icons.play_arrow),
                                  onPressed: (running || _busy) ? null : () => _play(file),
                                ),
                              ),
                            );
                          },
                        ),
                      ),
          ),
        ],
      ),
    );
  }
}

/// Pick an audio file on the phone (MP3, AAC, WAV...) and stream it to the actuator.
class PhoneStreamCard extends StatefulWidget {
  final OpenGutConnection connection;
  final OpenGutStatus? status;
  final void Function(Object error) onError;

  const PhoneStreamCard({super.key, required this.connection, required this.status, required this.onError});

  @override
  State<PhoneStreamCard> createState() => _PhoneStreamCardState();
}

class _PhoneStreamCardState extends State<PhoneStreamCard> {
  PhoneAudio? _audio;
  PhoneStreamer? _streamer;
  bool _decoding = false;
  double _sent = 0;
  int _underruns = 0;

  Future<void> _choose() async {
    final picked = await FilePicker.pickFile(type: FileType.audio);
    if (picked == null) return;

    setState(() {
      _decoding = true;
      _audio = null;
    });
    try {
      final source = picked.path ?? picked.uri.toString();
      final audio = await PhoneAudio.decode(source, picked.name);
      if (mounted) setState(() => _audio = audio);
    } catch (e) {
      widget.onError('Could not open ${picked.name}: $e');
    } finally {
      if (mounted) setState(() => _decoding = false);
    }
  }

  Future<void> _play() async {
    final audio = _audio;
    if (audio == null) return;

    final streamer = PhoneStreamer(widget.connection, audio, onProgress: (sent, underruns) {
      if (mounted) {
        setState(() {
          _sent = sent;
          _underruns = underruns;
        });
      }
    });
    setState(() {
      _streamer = streamer;
      _sent = 0;
      _underruns = 0;
    });

    try {
      await streamer.run();
    } catch (e) {
      widget.onError(e);
    } finally {
      if (mounted) setState(() => _streamer = null);
    }
  }

  String _format(Duration d) =>
      '${d.inMinutes}:${(d.inSeconds % 60).toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final audio = _audio;
    final status = widget.status;
    final boardPlaying = status?.phoneStream ?? false;
    final sending = _streamer != null;
    final otherModeRunning = (status?.modeRunning ?? false) && !boardPlaying;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text('Play from phone', style: theme.textTheme.labelLarge),
            const SizedBox(height: 4),
            if (_decoding)
              const Row(children: [
                SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2)),
                SizedBox(width: 8),
                Text('Decoding…'),
              ])
            else if (audio == null)
              Text('MP3, AAC, WAV, FLAC or OGG, streamed at 8 kHz stereo.', style: theme.textTheme.bodySmall)
            else ...[
              Text(audio.name, style: theme.textTheme.titleMedium),
              Text(
                '${_format(audio.duration)} · from ${(audio.sourceRate / 1000).toStringAsFixed(1)} kHz '
                '${audio.sourceChannels == 1 ? 'mono' : 'stereo'}',
                style: theme.textTheme.bodySmall,
              ),
            ],
            if (sending || boardPlaying) ...[
              const SizedBox(height: 8),
              LinearProgressIndicator(value: _sent),
              const SizedBox(height: 4),
              Text(
                '${sending ? 'Streaming to the actuator' : 'Playing the last ½ s…'}'
                '${_underruns > 0 ? ' · $_underruns gaps (radio stalls)' : ''}',
                style: theme.textTheme.bodySmall,
              ),
            ],
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: (_decoding || sending || boardPlaying) ? null : _choose,
                    icon: const Icon(Icons.folder_open),
                    label: const Text('Choose file'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: (sending || boardPlaying)
                      ? FilledButton.tonalIcon(
                          onPressed: () => _streamer != null ? _streamer!.stop() : widget.connection.stopMode(),
                          icon: const Icon(Icons.stop),
                          label: const Text('Stop'),
                        )
                      : FilledButton.icon(
                          onPressed: (audio == null || otherModeRunning || status == null) ? null : _play,
                          icon: const Icon(Icons.play_arrow),
                          label: const Text('Play'),
                        ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
