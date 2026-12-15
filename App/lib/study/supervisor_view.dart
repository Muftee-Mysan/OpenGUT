import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:share_plus/share_plus.dart';

import 'study_platform.dart';
import 'study_format.dart';
import 'study_models.dart';
import 'study_service.dart';
import 'study_widgets.dart';
import 'study_theme.dart';

/// Supervisor dashboard (owner and admins): every session, every
/// participant, and the study settings (join code, option lists).
class SupervisorView extends StatefulWidget {
  final Membership membership;

  const SupervisorView({super.key, required this.membership});

  @override
  State<SupervisorView> createState() => _SupervisorViewState();
}

class _SupervisorViewState extends State<SupervisorView> {
  final _service = StudyService.instance;
  late Stream<List<Member>> _members;
  late Stream<List<SessionLog>> _sessions;

  /// Names and emails, loaded once per member (owner/admin only).
  final Map<String, MemberProfile> _profiles = {};
  final Set<String> _loading = {};

  String get _orgId => widget.membership.org.id;

  @override
  void initState() {
    super.initState();
    _members = _service.members(_orgId);
    _sessions = _service.allSessions(_orgId);
  }

  void _loadProfiles(List<Member> members) {
    for (final m in members) {
      if (_profiles.containsKey(m.uid) || _loading.contains(m.uid)) continue;
      _loading.add(m.uid);
      _service.profile(_orgId, m.uid).then((p) {
        if (mounted) setState(() => _profiles[m.uid] = p);
      }).catchError((_) {}).whenComplete(() => _loading.remove(m.uid));
    }
  }

  @override
  Widget build(BuildContext context) {
    return StreamBuilder<List<Member>>(
      stream: _members,
      builder: (context, mSnap) {
        final members = mSnap.data ?? <Member>[];
        if (members.isNotEmpty) {
          WidgetsBinding.instance.addPostFrameCallback((_) => _loadProfiles(members));
        }
        return StreamBuilder<List<SessionLog>>(
          stream: _sessions,
          builder: (context, sSnap) {
            final sessions = sSnap.data ?? <SessionLog>[];
            final byUid = {for (final m in members) m.uid: m};
            String pid(SessionLog s) => byUid[s.userId]?.participantId ?? s.participantId;
            String name(String uid) => _profiles[uid]?.name ?? '';

            if (sSnap.hasError || mSnap.hasError) {
              return Center(
                child: Padding(
                  padding: EdgeInsets.all(24),
                  child: Text('Could not load the study data:\n${sSnap.error ?? mSnap.error}',
                      textAlign: TextAlign.center, style: TextStyle(color: context.mutedText)),
                ),
              );
            }

            return DefaultTabController(
              length: 3,
              child: Column(
                children: [
                  TabBar(
                    labelColor: context.textColor,
                    unselectedLabelColor: context.mutedText,
                    indicatorColor: context.liveColor,
                    tabs: [Tab(text: 'Sessions'), Tab(text: 'Participants'), Tab(text: 'Settings')],
                  ),
                  Expanded(
                    child: TabBarView(
                      children: [
                        _SessionsPage(
                          membership: widget.membership,
                          sessions: sessions,
                          members: members,
                          participantIdOf: pid,
                          nameOf: name,
                          loading: sSnap.connectionState == ConnectionState.waiting,
                        ),
                        _ParticipantsPage(
                          membership: widget.membership,
                          members: members,
                          sessions: sessions,
                          nameOf: name,
                          emailOf: (uid) => _profiles[uid]?.email ?? '',
                        ),
                        _SettingsPage(membership: widget.membership),
                      ],
                    ),
                  ),
                ],
              ),
            );
          },
        );
      },
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Sessions: filter, totals, export, list
// ─────────────────────────────────────────────────────────────────────────────
enum _Period { all, today, week, month }

class _SessionsPage extends StatefulWidget {
  final Membership membership;
  final List<SessionLog> sessions;
  final List<Member> members;
  final String Function(SessionLog) participantIdOf;
  final String Function(String uid) nameOf;
  final bool loading;

  const _SessionsPage({
    required this.membership,
    required this.sessions,
    required this.members,
    required this.participantIdOf,
    required this.nameOf,
    required this.loading,
  });

  @override
  State<_SessionsPage> createState() => _SessionsPageState();
}

class _SessionsPageState extends State<_SessionsPage> with AutomaticKeepAliveClientMixin {
  String? _uid; // null = everyone
  _Period _period = _Period.all;

  @override
  bool get wantKeepAlive => true;

  List<SessionLog> get _filtered {
    final now = DateTime.now();
    final from = switch (_period) {
      _Period.all => null,
      _Period.today => DateTime(now.year, now.month, now.day),
      _Period.week => now.subtract(Duration(days: 7)),
      _Period.month => now.subtract(Duration(days: 30)),
    };
    return widget.sessions.where((s) {
      if (_uid != null && s.userId != _uid) return false;
      if (from != null && (s.startedAt == null || s.startedAt!.isBefore(from))) return false;
      return true;
    }).toList();
  }

  /// 0 / 1: sessions CSV without / with names; 2 / 3: timeline CSV (one
  /// row per update during the recordings) without / with names.
  Future<void> _exportChoice(List<SessionLog> list, int choice) async {
    if (choice < 2) return _export(list, withNames: choice == 1);
    if (list.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('No sessions to export.')));
      return;
    }
    try {
      final message = await shareTimelineCsv(
        list,
        orgName: widget.membership.org.name,
        participantIdOf: widget.participantIdOf,
        nameOf: choice == 3 ? (s) => widget.nameOf(s.userId) : null,
      );
      if (message != null && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not export: $e')));
      }
    }
  }

  Future<void> _export(List<SessionLog> list, {required bool withNames}) async {
    if (list.isEmpty) {
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('No sessions to export.')));
      return;
    }
    try {
      final message = await shareSessionsCsv(
        list,
        orgName: widget.membership.org.name,
        participantIdOf: widget.participantIdOf,
        nameOf: withNames ? (s) => widget.nameOf(s.userId) : null,
      );
      if (message != null && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('Could not export: $e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final list = _filtered;
    final people = list.map((s) => s.userId).toSet().length;
    final sortedMembers = [...widget.members]
      ..sort((a, b) => a.participantId.compareTo(b.participantId));

    return ListView(
      padding: EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        Row(
          children: [
            Expanded(
              child: DropdownButtonFormField<String?>(
                // ignore: deprecated_member_use
                value: _uid, // follows _uid, which other controls change too
                isExpanded: true,
                decoration: InputDecoration(
                  labelText: 'Participant',
                  isDense: true,
                  border: OutlineInputBorder(),
                ),
                items: [
                  DropdownMenuItem<String?>(value: null, child: Text('Everyone')),
                  for (final m in sortedMembers)
                    DropdownMenuItem<String?>(
                      value: m.uid,
                      child: Text(
                        widget.nameOf(m.uid).isEmpty
                            ? m.participantId
                            : '${m.participantId} · ${widget.nameOf(m.uid)}',
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                ],
                onChanged: (v) => setState(() => _uid = v),
              ),
            ),
            PopupMenuButton<int>(
              icon: Icon(Icons.download, color: context.mutedText),
              tooltip: 'Export CSV',
              onSelected: (choice) => _exportChoice(list, choice),
              itemBuilder: (_) => [
                PopupMenuItem(value: 0, child: Text('Sessions CSV (participant IDs only)')),
                PopupMenuItem(value: 1, child: Text('Sessions CSV with names')),
                PopupMenuDivider(),
                PopupMenuItem(value: 2, child: Text('Timeline CSV: updates during recordings')),
                PopupMenuItem(value: 3, child: Text('Timeline CSV with names')),
              ],
            ),
          ],
        ),
        SizedBox(height: 10),
        Wrap(
          spacing: 8,
          children: [
            for (final p in _Period.values)
              ChoiceChip(
                label: Text(switch (p) {
                  _Period.all => 'All time',
                  _Period.today => 'Today',
                  _Period.week => '7 days',
                  _Period.month => '30 days',
                }),
                selected: _period == p,
                onSelected: (_) => setState(() => _period = p),
              ),
          ],
        ),
        SizedBox(height: 12),
        Row(
          children: [
            StatBox('Sessions', '${list.length}'),
            SizedBox(width: 8),
            StatBox('Recorded', fmtHours(totalTime(list))),
            SizedBox(width: 8),
            StatBox('Participants', '$people'),
          ],
        ),
        SizedBox(height: 4),
        if (widget.loading && widget.sessions.isEmpty)
          Padding(padding: EdgeInsets.all(32), child: Center(child: CircularProgressIndicator()))
        else if (list.isEmpty)
          Padding(
            padding: EdgeInsets.symmetric(vertical: 32),
            child: Text('No sessions for this filter yet.',
                textAlign: TextAlign.center, style: TextStyle(color: context.mutedText)),
          )
        else
          ...sessionsByDay(
            context,
            list,
            (s) => SessionTile(
              session: s,
              who: widget.participantIdOf(s),
              onTap: () => showSessionDetails(
                context,
                s,
                who: widget.participantIdOf(s),
                name: widget.nameOf(s.userId),
                onDelete: () => StudyService.instance.deleteSession(widget.membership.org.id, s.id),
              ),
            ),
          ),
      ],
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Participants: who is in the study, their totals; rename ID, role, remove
// ─────────────────────────────────────────────────────────────────────────────
class _ParticipantsPage extends StatelessWidget {
  final Membership membership;
  final List<Member> members;
  final List<SessionLog> sessions;
  final String Function(String uid) nameOf;
  final String Function(String uid) emailOf;

  const _ParticipantsPage({
    required this.membership,
    required this.members,
    required this.sessions,
    required this.nameOf,
    required this.emailOf,
  });

  int _rank(MemberRole r) => switch (r) {
        MemberRole.owner => 0,
        MemberRole.admin => 1,
        MemberRole.participant => 2,
      };

  Future<void> _edit(BuildContext context, Member m) async {
    final orgId = membership.org.id;
    final idCtrl = TextEditingController(text: m.participantId);
    var role = m.role;
    final isOwner = m.role == MemberRole.owner;
    final isMe = m.uid == membership.member.uid;

    final action = await showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: Text(nameOf(m.uid).isEmpty ? m.participantId : nameOf(m.uid)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (emailOf(m.uid).isNotEmpty)
                Text(emailOf(m.uid), style: TextStyle(color: context.mutedText, fontSize: 13)),
              SizedBox(height: 12),
              TextField(
                controller: idCtrl,
                textCapitalization: TextCapitalization.characters,
                decoration: InputDecoration(labelText: 'Participant ID (e.g. P001)'),
              ),
              SizedBox(height: 12),
              if (!isOwner && membership.member.role == MemberRole.owner)
                DropdownButtonFormField<MemberRole>(
                  initialValue: role,
                  decoration: InputDecoration(labelText: 'Role'),
                  items: [
                    DropdownMenuItem(value: MemberRole.participant, child: Text('Participant')),
                    DropdownMenuItem(value: MemberRole.admin, child: Text('Admin (sees all data)')),
                  ],
                  onChanged: (v) => setLocal(() => role = v ?? role),
                ),
            ],
          ),
          actions: [
            if (!isOwner && !isMe)
              TextButton(
                onPressed: () => Navigator.pop(ctx, 'remove'),
                child: Text('Remove', style: TextStyle(color: context.recordColor)),
              ),
            TextButton(onPressed: () => Navigator.pop(ctx), child: Text('Cancel')),
            TextButton(onPressed: () => Navigator.pop(ctx, 'save'), child: Text('Save')),
          ],
        ),
      ),
    );

    final service = StudyService.instance;
    try {
      if (action == 'save') {
        final newId = idCtrl.text.trim();
        if (newId.isNotEmpty && newId != m.participantId) {
          await service.setParticipantId(orgId, m.uid, newId);
        }
        if (role != m.role) await service.setRole(orgId, m.uid, role);
      } else if (action == 'remove' && context.mounted) {
        final ok = await showDialog<bool>(
          context: context,
          builder: (d) => AlertDialog(
            title: Text('Remove from the study?'),
            content: Text(
                'They can no longer add recordings. Their past session logs are kept.'),
            actions: [
              TextButton(onPressed: () => Navigator.pop(d, false), child: Text('Cancel')),
              TextButton(onPressed: () => Navigator.pop(d, true), child: Text('Remove')),
            ],
          ),
        );
        if (ok == true) await service.removeMember(orgId, m.uid);
      }
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not save: $e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final sorted = [...members]..sort((a, b) {
        final r = _rank(a.role).compareTo(_rank(b.role));
        return r != 0 ? r : a.participantId.compareTo(b.participantId);
      });

    return ListView(
      padding: EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        SectionTitle('${members.length} PEOPLE IN THIS STUDY'),
        for (final m in sorted) _tile(context, m),
        SizedBox(height: 12),
        Text(
          'New participants join with the study code (Settings tab). '
          'Tap a person to change their participant ID or role.',
          style: TextStyle(color: context.faintText, fontSize: 12),
        ),
      ],
    );
  }

  Widget _tile(BuildContext context, Member m) {
    final mine = sessions.where((s) => s.userId == m.uid).toList();
    final last = mine.isEmpty ? null : mine.first.startedAt; // sessions are newest first
    final name = nameOf(m.uid);
    final roleText = switch (m.role) {
      MemberRole.owner => 'Owner',
      MemberRole.admin => 'Admin',
      MemberRole.participant => null,
    };

    return Card(
      color: context.cardColor,
      margin: EdgeInsets.only(bottom: 8),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      child: ListTile(
        onTap: () => _edit(context, m),
        leading: CircleAvatar(
          backgroundColor: m.isManager ? context.warnColor.withValues(alpha: 0.25) : context.colors.primary.withValues(alpha: 0.35),
          child: Text(
            m.participantId.isEmpty ? '?' : m.participantId.characters.last,
            style: TextStyle(color: context.textColor),
          ),
        ),
        title: Row(
          children: [
            Flexible(
              child: Text(m.participantId,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(color: context.textColor, fontWeight: FontWeight.w600)),
            ),
            if (roleText != null) ...[
              SizedBox(width: 8),
              Container(
                padding: EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                decoration: BoxDecoration(
                  color: context.warnColor.withValues(alpha: 0.2),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: Text(roleText, style: TextStyle(color: context.warnColor, fontSize: 11)),
              ),
            ],
          ],
        ),
        subtitle: Text(
          '${name.isEmpty ? '' : '$name\n'}'
          '${mine.length} sessions · ${fmtHours(totalTime(mine))}'
          '${last == null ? '' : ' · last ${dayLabel(last)}'}',
          style: TextStyle(color: context.mutedText, fontSize: 12),
        ),
        isThreeLine: name.isNotEmpty,
        trailing: Icon(Icons.chevron_right, color: context.faintText),
      ),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Settings: study name, join code, option lists, account
// ─────────────────────────────────────────────────────────────────────────────
class _SettingsPage extends StatelessWidget {
  final Membership membership;

  const _SettingsPage({required this.membership});

  Organization get _org => membership.org;

  Future<void> _rename(BuildContext context) async {
    final ctrl = TextEditingController(text: _org.name);
    final v = await showDialog<String>(
      context: context,
      builder: (d) => AlertDialog(
        title: Text('Study name'),
        content: TextField(controller: ctrl, autofocus: true),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(d, ctrl.text), child: Text('Save')),
        ],
      ),
    );
    if (v != null && v.trim().isNotEmpty) {
      await StudyService.instance.renameOrganization(_org.id, v);
    }
  }

  Future<void> _addOption(BuildContext context, OptionCategory c) async {
    final ctrl = TextEditingController();
    final v = await showDialog<String>(
      context: context,
      builder: (d) => AlertDialog(
        title: Text('Add to "${c.title}"'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          textCapitalization: TextCapitalization.sentences,
          onSubmitted: (x) => Navigator.pop(d, x),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(d), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(d, ctrl.text), child: Text('Add')),
        ],
      ),
    );
    final value = v?.trim() ?? '';
    if (value.isEmpty) return;
    final opts = {for (final k in OptionCategory.values) k: [...?_org.options[k]]};
    if (!opts[c]!.contains(value)) opts[c]!.add(value);
    await StudyService.instance.updateOptions(_org.id, opts);
  }

  Future<void> _removeOption(OptionCategory c, String value) async {
    final opts = {for (final k in OptionCategory.values) k: [...?_org.options[k]]};
    opts[c]!.remove(value);
    await StudyService.instance.updateOptions(_org.id, opts);
  }

  @override
  Widget build(BuildContext context) {
    final user = StudyService.instance.user;
    final code = _org.joinCode;

    return ListView(
      padding: EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        SectionTitle('STUDY'),
        Card(
          color: context.cardColor,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          child: ListTile(
            title: Text(_org.name, style: TextStyle(color: context.textColor, fontWeight: FontWeight.w600)),
            subtitle: Text('Tap to rename', style: TextStyle(color: context.faintText, fontSize: 12)),
            trailing: Icon(Icons.edit_outlined, color: context.faintText),
            onTap: () => _rename(context),
          ),
        ),
        SectionTitle('JOIN CODE'),
        Container(
          padding: EdgeInsets.all(16),
          decoration: BoxDecoration(color: context.cardColor, borderRadius: BorderRadius.circular(12)),
          child: Column(
            children: [
              SelectableText(code,
                  style: TextStyle(
                      color: context.textColor, fontSize: 32, letterSpacing: 8, fontWeight: FontWeight.w700)),
              SizedBox(height: 4),
              Text('Participants enter this code in the app to join.',
                  style: TextStyle(color: context.mutedText, fontSize: 12)),
              SizedBox(height: 8),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  TextButton.icon(
                    onPressed: () async {
                      await Clipboard.setData(ClipboardData(text: code));
                      if (context.mounted) {
                        ScaffoldMessenger.of(context)
                            .showSnackBar(SnackBar(content: Text('Code copied')));
                      }
                    },
                    icon: Icon(Icons.copy, size: 18),
                    label: Text('Copy'),
                  ),
                  if (isPhone)
                    TextButton.icon(
                    onPressed: () => SharePlus.instance.share(ShareParams(
                      text: 'Join the "${_org.name}" study in the OpenGUT app with code: $code',
                    )),
                    icon: Icon(Icons.share, size: 18),
                    label: Text('Share'),
                  ),
                ],
              ),
            ],
          ),
        ),
        SectionTitle('OPTIONS PARTICIPANTS CAN CHOOSE'),
        for (final c in OptionCategory.values)
          Container(
            margin: EdgeInsets.only(bottom: 8),
            padding: EdgeInsets.fromLTRB(14, 10, 14, 12),
            decoration: BoxDecoration(color: context.cardColor, borderRadius: BorderRadius.circular(12)),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(c.title,
                    style: TextStyle(color: context.textColor, fontWeight: FontWeight.w600)),
                SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final o in _org.options[c] ?? <String>[])
                      InputChip(
                        label: Text(o),
                        onDeleted: () => _removeOption(c, o),
                        backgroundColor: context.colors.surfaceContainerHighest,
                      ),
                    ActionChip(
                      avatar: Icon(Icons.add, size: 18),
                      label: Text('Add'),
                      onPressed: () => _addOption(context, c),
                    ),
                  ],
                ),
              ],
            ),
          ),
        Text(
          'Participants can also add their own options; those are saved only for them '
          'and appear in their session logs.',
          style: TextStyle(color: context.faintText, fontSize: 12),
        ),
        SectionTitle('ACCOUNT'),
        Card(
          color: context.cardColor,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          child: ListTile(
            leading: Icon(Icons.person_outline, color: context.mutedText),
            title: Text(user?.displayName ?? '', style: TextStyle(color: context.textColor)),
            subtitle: Text(
              '${user?.email ?? ''} · ${membership.member.role == MemberRole.owner ? 'Owner' : 'Admin'}',
              style: TextStyle(color: context.mutedText, fontSize: 12),
            ),
          ),
        ),
        SizedBox(height: 8),
        OutlinedButton.icon(
          onPressed: () => StudyService.instance.signOut(),
          icon: Icon(Icons.logout),
          label: Text('Sign out'),
        ),
      ],
    );
  }
}
