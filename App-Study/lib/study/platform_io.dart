import 'dart:io';

import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

/// Phone / Windows version of the platform helpers (see platform_utils.dart).

bool get isPhone => Platform.isAndroid || Platform.isIOS;

/// Phone: share sheet (Drive, e-mail...). Returns null.
/// Windows: saves in Downloads, shows it in Explorer, returns a message.
Future<String?> saveCsv(String fileName, String content, String subject) async {
  if (!isPhone) {
    final dir = await getDownloadsDirectory() ?? await getApplicationDocumentsDirectory();
    final file = File('${dir.path}${Platform.pathSeparator}$fileName');
    // UTF-8 byte-order mark so Excel shows non-English text correctly.
    await file.writeAsString('﻿${content.replaceAll('\n', '\r\n')}');
    if (Platform.isWindows) {
      await Process.run('explorer', ['/select,', file.path]);
    }
    return 'Saved ${file.path}';
  }

  final dir = await getTemporaryDirectory();
  final file = File('${dir.path}/$fileName');
  await file.writeAsString(content);
  await Share.shareXFiles([XFile(file.path, mimeType: 'text/csv')], subject: subject);
  return null;
}
