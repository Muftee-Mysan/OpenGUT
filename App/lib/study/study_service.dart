import 'dart:async';
import 'dart:math';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/foundation.dart';

import 'study_models.dart';

/// Everything the app reads from and writes to Firebase.
///
/// Writes made during a recording (start, context changes, end) are NOT
/// awaited: Firestore saves them on the phone at once and uploads them when
/// there is internet, so recording works offline. Setup steps (sign up,
/// create or join an organization) need internet and are awaited.
class StudyService {
  StudyService._();
  static final StudyService instance = StudyService._();

  FirebaseAuth get _auth => FirebaseAuth.instance;
  FirebaseFirestore get _db => FirebaseFirestore.instance;

  /// The signed-in user's study, for the rest of the app (null when signed
  /// out, not in a study, or Firebase is not available). Set by the app.
  final ValueNotifier<Membership?> current = ValueNotifier(null);

  // ── Paths ─────────────────────────────────────────────────────────────────

  CollectionReference<Map<String, dynamic>> get _orgs => _db.collection('organizations');
  DocumentReference<Map<String, dynamic>> _org(String orgId) => _orgs.doc(orgId);
  CollectionReference<Map<String, dynamic>> _members(String orgId) =>
      _org(orgId).collection('members');
  DocumentReference<Map<String, dynamic>> _profile(String orgId, String uid) =>
      _members(orgId).doc(uid).collection('private').doc('profile');
  CollectionReference<Map<String, dynamic>> _sessions(String orgId) =>
      _org(orgId).collection('sessions');
  DocumentReference<Map<String, dynamic>> _userDoc(String uid) => _db.collection('users').doc(uid);
  DocumentReference<Map<String, dynamic>> _joinCode(String code) =>
      _db.collection('joinCodes').doc(code);

  // ── Accounts ──────────────────────────────────────────────────────────────

  User? get user => _auth.currentUser;
  Stream<User?> authChanges() => _auth.authStateChanges();

  Future<void> signIn(String email, String password) =>
      _auth.signInWithEmailAndPassword(email: email.trim(), password: password);

  Future<void> signUp(String name, String email, String password) async {
    final cred = await _auth.createUserWithEmailAndPassword(email: email.trim(), password: password);
    await cred.user?.updateDisplayName(name.trim());
    await cred.user?.reload();
  }

  Future<void> resetPassword(String email) => _auth.sendPasswordResetEmail(email: email.trim());

  Future<void> signOut() => _auth.signOut();

  /// Plain-language message for a sign-in / sign-up error.
  static String authMessage(Object e) {
    if (e is FirebaseAuthException) {
      return switch (e.code) {
        'invalid-email' => 'That email address is not valid.',
        'user-not-found' || 'wrong-password' || 'invalid-credential' =>
          'Email or password is not correct.',
        'email-already-in-use' => 'An account with this email already exists. Sign in instead.',
        'weak-password' => 'Use a password of at least 6 characters.',
        'network-request-failed' => 'No internet connection.',
        'too-many-requests' => 'Too many attempts. Wait a few minutes and try again.',
        _ => e.message ?? e.code,
      };
    }
    return e.toString();
  }

  // ── Which organization am I in? ───────────────────────────────────────────

  /// The signed-in user's organization and membership, live.
  /// Emits null when the user has not joined an organization (or was
  /// removed from it).
  Stream<Membership?> membership(String uid) {
    late final StreamController<Membership?> out;
    StreamSubscription<dynamic>? userSub, orgSub, memberSub;
    Organization? org;
    Member? member;
    String? currentOrg;

    void cancelInner() {
      orgSub?.cancel();
      memberSub?.cancel();
      orgSub = null;
      memberSub = null;
      org = null;
      member = null;
    }

    void emit() {
      if (org != null && member != null && !out.isClosed) out.add(Membership(org!, member!));
    }

    void none() {
      if (!out.isClosed) out.add(null);
    }

    out = StreamController<Membership?>(
      onListen: () {
        userSub = _userDoc(uid).snapshots(includeMetadataChanges: true).listen((u) {
          // First start without internet: the cache doesn't know yet; wait
          // for the server rather than showing "join a study".
          if (!u.exists && u.metadata.isFromCache) return;
          final orgId = u.data()?['orgId'] as String?;
          if (orgId == currentOrg && orgSub != null) return; // unchanged
          cancelInner();
          currentOrg = orgId;
          if (orgId == null || orgId.isEmpty) return none();

          orgSub = _org(orgId).snapshots().listen((d) {
            if (!d.exists) return none();
            org = Organization.fromDoc(d);
            emit();
          }, onError: (_) => none()); // no longer a member: access denied

          memberSub = _members(orgId).doc(uid).snapshots().listen((d) {
            if (!d.exists) return none();
            member = Member.fromDoc(d);
            emit();
          }, onError: (_) => none());
        }, onError: (Object e) {
          if (!out.isClosed) out.addError(e);
        });
      },
      onCancel: () {
        userSub?.cancel();
        cancelInner();
      },
    );
    return out.stream;
  }

  // ── Create or join an organization (needs internet) ───────────────────────

  static const _codeChars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'; // no 0/O, 1/I

  Future<String> _newJoinCode() async {
    final rnd = Random.secure();
    for (var attempt = 0; attempt < 10; attempt++) {
      final code = List.generate(6, (_) => _codeChars[rnd.nextInt(_codeChars.length)]).join();
      final taken = await _joinCode(code).get();
      if (!taken.exists) return code;
    }
    throw Exception('Could not make a join code. Try again.');
  }

  String get _myName {
    final u = user!;
    final n = u.displayName?.trim() ?? '';
    return n.isNotEmpty ? n : (u.email ?? '');
  }

  /// Creates an organization with the signed-in user as its owner.
  Future<void> createOrganization(String name) async {
    final u = user!;
    final code = await _newJoinCode();
    final orgRef = _orgs.doc();
    final batch = _db.batch();
    batch.set(orgRef, {
      'name': name.trim(),
      'ownerId': u.uid,
      'joinCode': code,
      'options': optionsToJson(kDefaultOptions),
      'createdAt': FieldValue.serverTimestamp(),
    });
    batch.set(_members(orgRef.id).doc(u.uid), {
      'role': 'owner',
      'participantId': 'OWNER',
      'joinCode': code,
      'joinedAt': FieldValue.serverTimestamp(),
      'customOptions': <String, Object>{},
    });
    batch.set(_profile(orgRef.id, u.uid), {'name': _myName, 'email': u.email ?? ''});
    batch.set(_joinCode(code), {'orgId': orgRef.id});
    batch.set(_userDoc(u.uid), {'orgId': orgRef.id});
    await batch.commit();
  }

  /// Joins the organization that owns [code] as a participant.
  Future<void> joinOrganization(String code) async {
    final u = user!;
    final c = code.trim().toUpperCase();
    final snap = await _joinCode(c).get();
    final orgId = snap.data()?['orgId'] as String?;
    if (orgId == null) throw Exception('No study found with code $c. Check the code.');

    final memberRef = _members(orgId).doc(u.uid);
    final existing = await memberRef.get().then((d) => d.exists, onError: (_) => false);

    final batch = _db.batch();
    if (!existing) {
      batch.set(memberRef, {
        'role': 'participant',
        // Pseudonymous ID; the supervisor can rename it (e.g. P001).
        'participantId': 'P-${u.uid.substring(0, 5).toUpperCase()}',
        'joinCode': c,
        'joinedAt': FieldValue.serverTimestamp(),
        'customOptions': <String, Object>{},
      });
      batch.set(_profile(orgId, u.uid), {'name': _myName, 'email': u.email ?? ''});
    }
    batch.set(_userDoc(u.uid), {'orgId': orgId});
    await batch.commit();
  }

  /// Leaves the current organization on this account (data stays).
  Future<void> leaveOrganization() => _userDoc(user!.uid).delete();

  // ── Recording sessions (work offline) ─────────────────────────────────────

  /// Logs the start of a recording; returns the new session's id at once.
  String startSession(Membership m, SessionContext ctx,
      {required DateTime startedAt, String? deviceName}) {
    final ref = _sessions(m.org.id).doc();
    _fireAndForget(ref.set({
      'userId': m.member.uid,
      'participantId': m.member.participantId,
      'deviceName': deviceName,
      'startedAt': Timestamp.fromDate(startedAt),
      'endedAt': null,
      'durationSec': null,
      ...ctx.toJson(),
      'createdAt': FieldValue.serverTimestamp(),
    }));
    return ref.id;
  }

  void updateSession(String orgId, String sessionId, Map<String, Object?> data) {
    _fireAndForget(_sessions(orgId).doc(sessionId).update(data));
  }

  /// Adds a change or comment made during the recording (see ContextChange).
  void addSessionChange(String orgId, String sessionId, ContextChange change) {
    updateSession(orgId, sessionId, {
      'changes': FieldValue.arrayUnion([change.toJson()]),
    });
  }

  void endSession(
    String orgId,
    String sessionId, {
    required DateTime endedAt,
    required int durationSec,
  }) {
    updateSession(orgId, sessionId, {
      'endedAt': Timestamp.fromDate(endedAt),
      'durationSec': durationSec,
    });
  }

  /// Adds the board's bowel-sound analysis of a recording to my session log
  /// of it (the session whose phoneFile is [fileName]). Returns false when
  /// there is no such session, e.g. it was recorded without the app.
  Future<bool> addAnalysis(
    Membership m,
    String fileName, {
    required int events,
    required double perMinute,
    required int analysedSec,
    required Map<String, int> byType,
  }) async {
    final q = await _sessions(m.org.id)
        .where('userId', isEqualTo: m.member.uid)
        .where('phoneFile', isEqualTo: fileName)
        .get();
    if (q.docs.isEmpty) return false;
    final detection = {
      'events': events,
      'perMinute': perMinute,
      'analysedSec': analysedSec,
      'byType': byType,
      'source': 'board',
      'at': FieldValue.serverTimestamp(),
    };
    for (final d in q.docs) {
      _fireAndForget(d.reference.update({'detection': detection}));
    }
    return true;
  }

  void _fireAndForget(Future<void> f) {
    f.catchError((Object e) => debugPrint('Firestore write failed: $e'));
  }

  /// A participant's own option (e.g. a new mood), kept for next time.
  Future<void> addCustomOption(Membership m, OptionCategory c, String value) =>
      _members(m.org.id).doc(m.member.uid).update({
        'customOptions.${c.key}': FieldValue.arrayUnion([value.trim()]),
      });

  /// My own sessions, newest first.
  Stream<List<SessionLog>> mySessions(Membership m) => _sessions(m.org.id)
      .where('userId', isEqualTo: m.member.uid)
      .snapshots()
      .map((q) => _sorted(q.docs.map(SessionLog.fromDoc)));

  // ── Supervisor (owner / admin) ────────────────────────────────────────────

  Stream<List<Member>> members(String orgId) =>
      _members(orgId).snapshots().map((q) => q.docs.map(Member.fromDoc).toList());

  /// All sessions in the organization, newest first.
  Stream<List<SessionLog>> allSessions(String orgId, {int limit = 2000}) => _sessions(orgId)
      .orderBy('startedAt', descending: true)
      .limit(limit)
      .snapshots()
      .map((q) => q.docs.map(SessionLog.fromDoc).toList());

  Future<MemberProfile> profile(String orgId, String uid) async =>
      MemberProfile.fromMap((await _profile(orgId, uid).get()).data());

  Future<void> setParticipantId(String orgId, String uid, String participantId) =>
      _members(orgId).doc(uid).update({'participantId': participantId.trim()});

  Future<void> setRole(String orgId, String uid, MemberRole role) =>
      _members(orgId).doc(uid).update({'role': role.name});

  Future<void> removeMember(String orgId, String uid) => _members(orgId).doc(uid).delete();

  Future<void> deleteSession(String orgId, String sessionId) =>
      _sessions(orgId).doc(sessionId).delete();

  Future<void> updateOptions(String orgId, Map<OptionCategory, List<String>> options) =>
      _org(orgId).update({'options': optionsToJson(options)});

  Future<void> renameOrganization(String orgId, String name) =>
      _org(orgId).update({'name': name.trim()});

  List<SessionLog> _sorted(Iterable<SessionLog> s) {
    final list = s.toList();
    list.sort((a, b) => (b.startedAt ?? DateTime(0)).compareTo(a.startedAt ?? DateTime(0)));
    return list;
  }
}
