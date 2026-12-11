import 'package:cloud_firestore/cloud_firestore.dart';

/// Data kept in Firestore for the study (see study_service.dart for where).
///
///   organizations/{orgId}                 Organization
///   organizations/{orgId}/members/{uid}   Member
///     └ private/profile                   MemberProfile (name, email)
///   organizations/{orgId}/sessions/{id}   SessionLog
///   joinCodes/{code}                      { orgId }
///   users/{uid}                           { orgId }  (which organization I belong to)

/// The three kinds of choices a participant makes before recording.
enum OptionCategory { posture, meal, mood }

extension OptionCategoryText on OptionCategory {
  String get key => name; // Firestore field name
  String get title => switch (this) {
        OptionCategory.posture => 'Position',
        OptionCategory.meal => 'Meal',
        OptionCategory.mood => 'How do you feel?',
      };
  bool get multiSelect => this == OptionCategory.mood;
}

/// Options offered to everybody in the organization (the supervisor can
/// edit them in Study > Settings).
const Map<OptionCategory, List<String>> kDefaultOptions = {
  OptionCategory.posture: ['Sitting', 'Standing', 'Lying down', 'Sleeping', 'Walking'],
  OptionCategory.meal: [
    'Before breakfast',
    'After breakfast',
    'Before lunch',
    'After lunch',
    'Before dinner',
    'After dinner',
    'Fasting',
    'After a snack',
  ],
  OptionCategory.mood: [
    'Relaxed',
    'Happy',
    'Stressed',
    'Anxious',
    'Sad',
    'Depressed',
    'Angry',
    'Tired',
    'Hungry',
    'Thirsty',
    'Full',
    'Bloated',
    'Warm',
    'Cold',
  ],
};

Map<OptionCategory, List<String>> _readOptions(Object? raw) {
  final out = <OptionCategory, List<String>>{};
  final map = raw is Map ? raw : const {};
  for (final c in OptionCategory.values) {
    final list = map[c.key];
    out[c] = list is List ? list.map((e) => e.toString()).toList() : <String>[];
  }
  return out;
}

Map<String, List<String>> optionsToJson(Map<OptionCategory, List<String>> o) =>
    {for (final c in OptionCategory.values) c.key: o[c] ?? []};

DateTime? _date(Object? v) => v is Timestamp ? v.toDate() : null;

class Organization {
  final String id;
  final String name;
  final String ownerId;
  final String joinCode;
  final Map<OptionCategory, List<String>> options;

  Organization({
    required this.id,
    required this.name,
    required this.ownerId,
    required this.joinCode,
    required this.options,
  });

  factory Organization.fromDoc(DocumentSnapshot<Map<String, dynamic>> d) {
    final m = d.data() ?? const {};
    final opts = _readOptions(m['options']);
    // An organization made before an option list existed gets the defaults.
    for (final c in OptionCategory.values) {
      if (opts[c]!.isEmpty) opts[c] = List.of(kDefaultOptions[c]!);
    }
    return Organization(
      id: d.id,
      name: (m['name'] ?? '') as String,
      ownerId: (m['ownerId'] ?? '') as String,
      joinCode: (m['joinCode'] ?? '') as String,
      options: opts,
    );
  }
}

enum MemberRole { owner, admin, participant }

MemberRole _role(Object? v) => switch (v) {
      'owner' => MemberRole.owner,
      'admin' => MemberRole.admin,
      _ => MemberRole.participant,
    };

class Member {
  final String uid;
  final MemberRole role;
  final String participantId;
  final DateTime? joinedAt;
  final Map<OptionCategory, List<String>> customOptions;

  Member({
    required this.uid,
    required this.role,
    required this.participantId,
    required this.joinedAt,
    required this.customOptions,
  });

  bool get isManager => role == MemberRole.owner || role == MemberRole.admin;

  factory Member.fromDoc(DocumentSnapshot<Map<String, dynamic>> d) {
    final m = d.data() ?? const {};
    return Member(
      uid: d.id,
      role: _role(m['role']),
      participantId: (m['participantId'] ?? '') as String,
      joinedAt: _date(m['joinedAt']),
      customOptions: _readOptions(m['customOptions']),
    );
  }
}

/// Private details: readable only by the person and the owner/admins.
class MemberProfile {
  final String name;
  final String email;

  const MemberProfile({required this.name, required this.email});

  factory MemberProfile.fromMap(Map<String, dynamic>? m) => MemberProfile(
        name: (m?['name'] ?? '') as String,
        email: (m?['email'] ?? '') as String,
      );
}

/// What the participant selected for one recording.
class SessionContext {
  String? posture;
  String? meal;
  final Set<String> moods;
  String notes;

  SessionContext({this.posture, this.meal, Set<String>? moods, this.notes = ''})
      : moods = moods ?? <String>{};

  SessionContext copy() =>
      SessionContext(posture: posture, meal: meal, moods: {...moods}, notes: notes);

  bool get isEmpty => posture == null && meal == null && moods.isEmpty && notes.trim().isEmpty;

  /// One line for cards: "Sitting · After lunch · Hungry, Stressed".
  String get summary {
    final parts = [
      if (posture != null) posture!,
      if (meal != null) meal!,
      if (moods.isNotEmpty) moods.join(', '),
    ];
    return parts.isEmpty ? 'Nothing selected' : parts.join('  ·  ');
  }

  Map<String, Object?> toJson() => {
        'posture': posture,
        'meal': meal,
        'moods': moods.toList(),
        'notes': notes.trim(),
      };
}

/// One recording, as logged in Firestore.
class SessionLog {
  final String id;
  final String userId;
  final String participantId; // at the time of recording
  final String? deviceName;
  final DateTime? startedAt;
  final DateTime? endedAt;
  final int? durationSec;
  final String? posture;
  final String? meal;
  final List<String> moods;
  final String notes;
  final String? phoneFile;
  final int? events;
  final double? eventsPerMin;
  final int? analysedSec;
  final int? audioLostMs;
  final String? endReason;

  SessionLog({
    required this.id,
    required this.userId,
    required this.participantId,
    this.deviceName,
    this.startedAt,
    this.endedAt,
    this.durationSec,
    this.posture,
    this.meal,
    this.moods = const [],
    this.notes = '',
    this.phoneFile,
    this.events,
    this.eventsPerMin,
    this.analysedSec,
    this.audioLostMs,
    this.endReason,
  });

  bool get finished => endedAt != null;

  Duration get duration => Duration(
      seconds: durationSec ??
          (startedAt == null ? 0 : DateTime.now().difference(startedAt!).inSeconds));

  factory SessionLog.fromDoc(DocumentSnapshot<Map<String, dynamic>> d) {
    final m = d.data() ?? const {};
    final det = m['detection'] is Map ? m['detection'] as Map : const {};
    return SessionLog(
      id: d.id,
      userId: (m['userId'] ?? '') as String,
      participantId: (m['participantId'] ?? '') as String,
      deviceName: m['deviceName'] as String?,
      startedAt: _date(m['startedAt']),
      endedAt: _date(m['endedAt']),
      durationSec: (m['durationSec'] as num?)?.toInt(),
      posture: m['posture'] as String?,
      meal: m['meal'] as String?,
      moods: (m['moods'] is List) ? (m['moods'] as List).map((e) => '$e').toList() : [],
      notes: (m['notes'] ?? '') as String,
      phoneFile: m['phoneFile'] as String?,
      events: (det['events'] as num?)?.toInt(),
      eventsPerMin: (det['perMinute'] as num?)?.toDouble(),
      analysedSec: (det['analysedSec'] as num?)?.toInt(),
      audioLostMs: (m['audioLostMs'] as num?)?.toInt(),
      endReason: m['endReason'] as String?,
    );
  }
}

/// Signed-in user's place in the study: their organization and membership.
class Membership {
  final Organization org;
  final Member member;

  Membership(this.org, this.member);

  bool get isManager => member.isManager;

  /// Organization options plus the ones this person added.
  List<String> optionsFor(OptionCategory c) {
    final all = <String>[...?org.options[c]];
    for (final o in member.customOptions[c] ?? <String>[]) {
      if (!all.contains(o)) all.add(o);
    }
    return all;
  }
}
