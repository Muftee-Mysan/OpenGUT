import 'dart:convert';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

/// Browser version of the platform helpers (see platform_utils.dart).

bool get isPhone => false;

/// Downloads the CSV through the browser (it lands in Downloads).
Future<String?> saveCsv(String fileName, String content, String subject) async {
  // UTF-8 byte-order mark so Excel shows non-English text correctly.
  final bytes = utf8.encode('﻿${content.replaceAll('\n', '\r\n')}');
  final blob = web.Blob(<JSAny>[bytes.toJS].toJS, web.BlobPropertyBag(type: 'text/csv'));
  final url = web.URL.createObjectURL(blob);
  final link = web.HTMLAnchorElement()
    ..href = url
    ..download = fileName;
  web.document.body!.append(link);
  link.click();
  link.remove();
  web.URL.revokeObjectURL(url);
  return 'Downloaded $fileName';
}
