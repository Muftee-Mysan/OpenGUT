import 'package:flutter/foundation.dart';

import '../ble_audio_manager.dart';
import 'study_models.dart';
import 'study_service.dart';

/// Turns the device's recordings into session logs in Firestore.
///
///   device starts recording  -> a session is created (start time, who,
///                               device, the selected position/meal/mood)
///   participant edits        -> right after the start: the starting details
///                               are corrected; later: a timed change is
///                               added (the starting details stay)
///   comment                  -> a timed comment is added
///   phone starts saving      -> the phone's WAV file name is added
///   device stops recording   -> end time, duration, detection summary
///
/// The selections stay for the next recording, but are marked unconfirmed
/// so the app asks "is this still right?" when the next one starts.
class SessionTracker extends ChangeNotifier {
  SessionTracker(this.manager, this._membership);

  final BleAudioManager manager;
  Membership _membership;

  SessionContext _context = SessionContext();
  bool _confirmed = false;

  String? _activeId;
  String? _activeOrgId;
  DateTime? _startedAt;

  /// Details at the start of the running recording, and what changed since.
  SessionContext? _startContext;
  final List<ContextChange> _changes = [];

  /// Edits this soon after the start correct the starting details (the app
  /// asks for them as a recording starts) instead of logging a change.
  static const _startWindow = Duration(minutes: 2);

  Membership get membership => _membership;
  SessionContext get context => _context;

  /// True once the participant has looked at the selections for the
  /// coming (or running) recording.
  bool get confirmed => _confirmed;

  bool get active => _activeId != null;
  DateTime? get startedAt => _startedAt;
  SessionContext? get startContext => _startContext;
  List<ContextChange> get changes => List.unmodifiable(_changes);

  int get _offsetSec => _startedAt == null ? 0 : DateTime.now().difference(_startedAt!).inSeconds;

  set membership(Membership m) {
    _membership = m;
    notifyListeners();
  }

  /// Call when the device starts or stops recording.
  void onRecordingChanged(bool recording) {
    if (recording) {
      _start();
    } else {
      _end();
    }
  }

  /// New selections from the form.
  void updateContext(SessionContext ctx) {
    final previous = _context;
    _context = ctx.copy();
    _confirmed = true;
    if (_activeId != null) {
      final correcting =
          _changes.isEmpty && DateTime.now().difference(_startedAt!) < _startWindow;
      if (correcting) {
        _startContext = _context.copy();
        StudyService.instance.updateSession(_activeOrgId!, _activeId!, _context.toJson());
      } else {
        // a new note typed in the form is logged with the change
        final note = _context.notes.trim();
        _addChange(ContextChange(
          offsetSec: _offsetSec,
          at: DateTime.now(),
          details: true,
          posture: _context.posture,
          meal: _context.meal,
          moods: _context.moods.toList(),
          comment: note != previous.notes.trim() ? note : '',
        ));
      }
    }
    notifyListeners();
  }

  /// Comment during the running recording, e.g. "cramps", "ate a biscuit".
  void addComment(String text) {
    final t = text.trim();
    if (_activeId == null || t.isEmpty) return;
    _addChange(ContextChange(offsetSec: _offsetSec, at: DateTime.now(), details: false, comment: t));
    notifyListeners();
  }

  void _addChange(ContextChange c) {
    _changes.add(c);
    StudyService.instance.addSessionChange(_activeOrgId!, _activeId!, c);
  }

  /// The recording's file: on the device's SD card (e.g. REC/20261212_014233.WAV),
  /// stored in the session's phoneFile field.
  void onPhoneFile(String fileName) {
    if (_activeId == null) return;
    StudyService.instance.updateSession(_activeOrgId!, _activeId!, {'phoneFile': fileName});
  }

  void _start() {
    if (_activeId != null) return;
    _startedAt = DateTime.now();
    _startContext = _context.copy();
    _changes.clear();
    _activeOrgId = _membership.org.id;
    _activeId = StudyService.instance.startSession(
      _membership,
      _context,
      startedAt: _startedAt!,
      deviceName: manager.deviceName,
    );
    notifyListeners();
  }

  void _end() {
    final id = _activeId;
    if (id == null) return;
    final end = DateTime.now();
    final det = manager.detectionSession;
    final rate = manager.sampleRate;

    StudyService.instance.endSession(
      _activeOrgId!,
      id,
      endedAt: end,
      durationSec: end.difference(_startedAt!).inSeconds,
      events: det.events,
      eventsPerMin: det.perMinute,
      analysedSec: det.analysedSeconds.round(),
      audioLostMs: rate > 0 ? manager.framesLost * 1000 ~/ rate : 0,
    );

    _activeId = null;
    _activeOrgId = null;
    _startedAt = null;
    _startContext = null;
    _changes.clear();
    _confirmed = false; // ask again before the next recording
    notifyListeners();
  }

  @override
  void dispose() {
    _end(); // app closing mid-recording: log what we have
    super.dispose();
  }
}
