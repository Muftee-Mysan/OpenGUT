import 'dart:convert';

import '../platform/platform.dart' as platform;

/// The share button (study join code) is for phones; a browser copies it.
bool get isPhone => !platform.isBrowser;

/// Saves a study CSV (Download/OpenGUT on the phone, a browser download on
/// the web) and returns a message saying where.
Future<String?> saveCsv(String fileName, String content, String subject) async {
  // UTF-8 byte-order mark so Excel shows non-English text correctly.
  final where = await platform.saveFile(
      fileName, utf8.encode('\uFEFF${content.replaceAll('\n', '\r\n')}'));
  return 'Saved $where';
}
