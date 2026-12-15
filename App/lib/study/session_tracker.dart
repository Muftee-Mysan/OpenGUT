import 'package:flutter/foundation.dart';

import '../opengut_ble.dart';
import 'study_models.dart';
import 'study_service.dart';

/// Turns the board's recordings into session logs in Firestore (Lithira
/// Budvin's App-Study tracker, driven here by the board's status).
///
///   board starts recording   -> a session is created (start time, who,
///                               board, the selected position/meal/mood)
///   participant edits        -> right after the start: the starting details
///                               are corrected; later: a timed change is
///                               added (the starting details stay)
///   comment                  -> a timed comment is added
///   board stops recording    -> end time and duration; the app then adds
///                               the recording's file name on the SD card
///   recording analysed       -> the bowel-sound summary (see AnalysisPage)
///
/// The selections stay for the next recording, but are marked unconfirmed
/// so the app asks "is this still right?" when the next one starts.
class SessionTracker extends ChangeNotifier {
  SessionTracker(this._membership);

  Membership _membership;

  SessionContext _context = SessionContext();
  bool _confirmed = false;

  String? _activeId;
  String? _activeOrgId;
  DateTime? _startedAt;
  DateTime? _lastSeen; // last status that said "recording"
  String? _deviceName;

  /// The session that ended last, until its file name is known.
  String? _endedId;
  String? _endedOrgId;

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

  /// Each status from the board. Returns true when a recording has just
  /// ended (the caller then looks up its file name, see [setRecordingFile]).
  /// A lost connection (null) changes nothing: the board keeps recording.
  bool onStatus(OpenGutStatus? status, {String? deviceName}) {
    if (status == null) return false;
    if (status.recording) {
      _lastSeen = DateTime.now();
      if (_activeId == null) {
        // Also when the app (re)connects to a recording already running.
        _start(_lastSeen!.subtract(Duration(milliseconds: status.modeElapsedMs)), deviceName);
      }
      return false;
    }
    if (_activeId != null) {
      _end();
      return true;
    }
    return false;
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

  /// The SD card file of the recording that just ended (e.g. REC/rec0012.wav),
  /// stored in the session's phoneFile field as in App-Study.
  void setRecordingFile(String fileName) {
    final id = _endedId;
    if (id == null) return;
    StudyService.instance.updateSession(_endedOrgId!, id, {'phoneFile': fileName});
    _endedId = null;
    _endedOrgId = null;
  }

  void _start(DateTime startedAt, String? deviceName) {
    _startedAt = startedAt;
    _deviceName = deviceName;
    _startContext = _context.copy();
    _changes.clear();
    _activeOrgId = _membership.org.id;
    _activeId = StudyService.instance.startSession(
      _membership,
      _context,
      startedAt: startedAt,
      deviceName: _deviceName,
    );
    notifyListeners();
  }

  void _end() {
    final id = _activeId;
    if (id == null) return;
    // The board stopped at most one status update after it was last seen
    // recording (or while the phone was away: then this is the best known).
    final end = _lastSeen ?? DateTime.now();

    StudyService.instance.endSession(
      _activeOrgId!,
      id,
      endedAt: end,
      durationSec: end.difference(_startedAt!).inSeconds,
    );

    _endedId = id;
    _endedOrgId = _activeOrgId;
    _activeId = null;
    _activeOrgId = null;
    _startedAt = null;
    _lastSeen = null;
    _startContext = null;
    _changes.clear();
    _confirmed = false; // ask again before the next recording
    notifyListeners();
  }
}
