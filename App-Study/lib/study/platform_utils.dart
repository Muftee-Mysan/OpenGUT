/// Platform helpers for the study screens: the phone / Windows version
/// uses files, the browser version downloads. Picked when the app is built.
export 'platform_io.dart' if (dart.library.js_interop) 'platform_web.dart';
