/// Turns a WAV file copied from the SD card into something the audio
/// player can play: a temporary file on phones and PCs, the bytes in the
/// browser. Picked when the app is built.
export 'sd_playback_io.dart' if (dart.library.js_interop) 'sd_playback_web.dart';
