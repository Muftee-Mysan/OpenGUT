import 'dart:io';

import '../files_tab.dart';

/// Kept so the study screens read as in App-Study; this app runs on phones.
bool get isPhone => true;

/// Saves a study CSV in Download/OpenGUT, next to the recordings, and
/// returns a message saying where.
Future<String?> saveCsv(String fileName, String content, String subject) async {
  final dir = FilesTab.folder;
  await dir.create(recursive: true);
  final file = File('${dir.path}/$fileName');
  // UTF-8 byte-order mark so Excel shows non-English text correctly.
  await file.writeAsString('﻿${content.replaceAll('\n', '\r\n')}');
  return 'Saved ${file.path}';
}
