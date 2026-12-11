/// Saves the received audio: to a WAV file on the phone / PC, or as a
/// download in the browser. Picked when the app is built.
export 'phone_recorder_io.dart' if (dart.library.js_interop) 'phone_recorder_web.dart';
