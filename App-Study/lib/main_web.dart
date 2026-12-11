import 'main.dart' as app;

/// Web start file, kept so `-t lib/main_web.dart` still works. The browser
/// version is now the full app (Find device, Gut activity, Live sound,
/// Recordings, Study); lib/main.dart decides what to show on each platform.
///
///   Run locally : flutter run -d chrome          (or -t lib/main_web.dart)
///   Build       : flutter build web
///   Publish     : firebase deploy --only hosting
void main() => app.main();
