import 'package:flutter/material.dart';

import '../phone_recorder_web.dart';
import '../theme.dart';

/// Browser version of the Recordings tab (see recordings_tab.dart): the
/// recordings downloaded from this tab. The files themselves are in the
/// computer's Downloads folder.
class RecordingsTab extends StatelessWidget {
  final Stream<String>? savedFiles; // unused here: the list updates itself
  final bool active;

  const RecordingsTab({super.key, this.savedFiles, this.active = true});

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<List<String>>(
      valueListenable: downloadedRecordings,
      builder: (context, names, _) => ListView(
        padding: EdgeInsets.fromLTRB(16, 12, 16, 24),
        children: [
          Container(
            padding: EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: context.cardColor,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.download, color: context.mutedText),
                SizedBox(width: 10),
                Expanded(
                  child: Text(
                    'In the browser, each recording is downloaded to your Downloads '
                    'folder when it stops: a WAV file and a JSON summary.\n\n'
                    'Keep this tab open while recording: closing or reloading it '
                    'loses the recording that is in progress. If the browser asks '
                    'whether this site may download multiple files, choose Allow.',
                    style: TextStyle(color: context.mutedText, fontSize: 13, height: 1.4),
                  ),
                ),
              ],
            ),
          ),
          SizedBox(height: 16),
          if (names.isEmpty)
            Padding(
              padding: EdgeInsets.symmetric(vertical: 32),
              child: Text('No recordings downloaded from this tab yet.',
                  textAlign: TextAlign.center, style: TextStyle(color: context.mutedText)),
            )
          else
            for (final n in names)
              ListTile(
                contentPadding: EdgeInsets.symmetric(horizontal: 4),
                leading: Icon(Icons.graphic_eq, color: context.okColor),
                title: Text(n, style: TextStyle(color: context.textColor, fontSize: 14)),
                subtitle: Text('Downloaded (WAV + JSON)',
                    style: TextStyle(color: context.mutedText, fontSize: 12)),
              ),
        ],
      ),
    );
  }
}
