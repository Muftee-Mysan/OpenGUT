import 'package:flutter/material.dart';

import 'session_tracker.dart';
import 'study_format.dart';
import 'study_models.dart';
import 'study_service.dart';
import 'study_theme.dart';


/// Opens the "About this recording" form. Returns the new selections, or
/// null if closed without saving. [prompt] adds a line at the top (used
/// when the app asks automatically as a recording starts).
Future<SessionContext?> showSessionForm(
  BuildContext context,
  Membership membership,
  SessionContext initial, {
  String? prompt,
}) {
  return showModalBottomSheet<SessionContext>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: context.colors.surfaceContainerLow,
    shape: RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(18))),
    builder: (_) => _SessionForm(membership: membership, initial: initial, prompt: prompt),
  );
}

class _SessionForm extends StatefulWidget {
  final Membership membership;
  final SessionContext initial;
  final String? prompt;

  const _SessionForm({required this.membership, required this.initial, this.prompt});

  @override
  State<_SessionForm> createState() => _SessionFormState();
}

class _SessionFormState extends State<_SessionForm> {
  late final SessionContext _ctx = widget.initial.copy();
  late final TextEditingController _notes = TextEditingController(text: _ctx.notes);

  // Options added in this form, shown before the membership stream updates.
  final Map<OptionCategory, List<String>> _added = {for (final c in OptionCategory.values) c: []};

  @override
  void dispose() {
    _notes.dispose();
    super.dispose();
  }

  List<String> _options(OptionCategory c) {
    final all = widget.membership.optionsFor(c);
    for (final o in _added[c]!) {
      if (!all.contains(o)) all.add(o);
    }
    // Keep a previous selection visible even if it was removed from the list.
    final selected = switch (c) {
      OptionCategory.posture => [if (_ctx.posture != null) _ctx.posture!],
      OptionCategory.meal => [if (_ctx.meal != null) _ctx.meal!],
      OptionCategory.mood => _ctx.moods.toList(),
    };
    for (final s in selected) {
      if (!all.contains(s)) all.add(s);
    }
    return all;
  }

  bool _isSelected(OptionCategory c, String o) => switch (c) {
        OptionCategory.posture => _ctx.posture == o,
        OptionCategory.meal => _ctx.meal == o,
        OptionCategory.mood => _ctx.moods.contains(o),
      };

  void _toggle(OptionCategory c, String o) {
    setState(() {
      switch (c) {
        case OptionCategory.posture:
          _ctx.posture = _ctx.posture == o ? null : o;
        case OptionCategory.meal:
          _ctx.meal = _ctx.meal == o ? null : o;
        case OptionCategory.mood:
          _ctx.moods.contains(o) ? _ctx.moods.remove(o) : _ctx.moods.add(o);
      }
    });
  }

  Future<void> _addOption(OptionCategory c) async {
    final controller = TextEditingController();
    final value = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Add to "${c.title}"'),
        content: TextField(
          controller: controller,
          autofocus: true,
          textCapitalization: TextCapitalization.sentences,
          decoration: InputDecoration(
            hintText: switch (c) {
              OptionCategory.posture => 'e.g. Reclining',
              OptionCategory.meal => 'e.g. After tea',
              OptionCategory.mood => 'e.g. Nervous',
            },
          ),
          onSubmitted: (v) => Navigator.pop(ctx, v),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(ctx, controller.text), child: Text('Add')),
        ],
      ),
    );
    final v = value?.trim() ?? '';
    if (v.isEmpty) return;
    setState(() {
      _added[c]!.add(v);
      if (!_isSelected(c, v)) _toggle(c, v);
    });
    // Saved to the profile, so it is offered next time too.
    StudyService.instance.addCustomOption(widget.membership, c, v).catchError((_) {});
  }

  void _save() {
    _ctx.notes = _notes.text;
    Navigator.pop(context, _ctx);
  }

  @override
  Widget build(BuildContext context) {
    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.9,
      minChildSize: 0.5,
      maxChildSize: 0.95,
      builder: (context, scroll) => Column(
        children: [
          SizedBox(height: 8),
          Container(
            width: 40,
            height: 4,
            decoration: BoxDecoration(color: context.faintText, borderRadius: BorderRadius.circular(2)),
          ),
          Expanded(
            child: ListView(
              controller: scroll,
              padding: EdgeInsets.fromLTRB(20, 12, 20, 16),
              children: [
                Text('About this recording',
                    style: TextStyle(color: context.textColor, fontSize: 20, fontWeight: FontWeight.w700)),
                SizedBox(height: 4),
                Text(
                  widget.prompt ?? 'Choose what fits right now. You can change it during the recording.',
                  style: TextStyle(color: context.mutedText, fontSize: 13),
                ),
                for (final c in OptionCategory.values) _section(c),
                SizedBox(height: 20),
                Text('Notes (optional)',
                    style: TextStyle(color: context.textColor, fontSize: 15, fontWeight: FontWeight.w600)),
                SizedBox(height: 8),
                TextField(
                  controller: _notes,
                  maxLines: 3,
                  textCapitalization: TextCapitalization.sentences,
                  decoration: InputDecoration(
                    hintText: 'Anything else, e.g. "had coffee 30 min ago"',
                    border: OutlineInputBorder(),
                  ),
                ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: EdgeInsets.fromLTRB(20, 8, 20, 12),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: _save,
                  style: FilledButton.styleFrom(
                    backgroundColor: context.colors.primary,
                    foregroundColor: context.colors.onPrimary,
                    padding: EdgeInsets.symmetric(vertical: 14),
                  ),
                  child: Text('Save', style: TextStyle(fontSize: 16)),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _section(OptionCategory c) {
    return Padding(
      padding: EdgeInsets.only(top: 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(c.title,
                  style: TextStyle(color: context.textColor, fontSize: 15, fontWeight: FontWeight.w600)),
              SizedBox(width: 8),
              Text(c.multiSelect ? 'choose any' : 'choose one',
                  style: TextStyle(color: context.faintText, fontSize: 12)),
            ],
          ),
          SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final o in _options(c))
                FilterChip(
                  label: Text(o),
                  selected: _isSelected(c, o),
                  showCheckmark: c.multiSelect,
                  onSelected: (_) => _toggle(c, o),
                  selectedColor: context.colors.primary.withValues(alpha: 0.55),
                  backgroundColor: context.colors.surfaceContainerHighest,
                  side: BorderSide(color: _isSelected(c, o) ? context.colors.primary : context.borderColor),
                  labelStyle: TextStyle(color: _isSelected(c, o) ? context.textColor : context.mutedText),
                ),
              ActionChip(
                avatar: Icon(Icons.add, size: 18, color: context.mutedText),
                label: Text('Add'),
                onPressed: () => _addOption(c),
                backgroundColor: Colors.transparent,
                side: BorderSide(color: context.faintText),
                labelStyle: TextStyle(color: context.mutedText),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Device tab card: what will be logged with the recording, and whether a
/// session is being logged right now.
class SessionContextCard extends StatelessWidget {
  final SessionTracker tracker;
  final VoidCallback onEdit;

  const SessionContextCard({super.key, required this.tracker, required this.onEdit});

  @override
  Widget build(BuildContext context) {
    final ctx = tracker.context;
    final active = tracker.active;
    final needsAttention = !tracker.confirmed;
    final m = tracker.membership;

    return Container(
      padding: EdgeInsets.fromLTRB(16, 12, 8, 12),
      decoration: BoxDecoration(
        color: context.cardColor,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: needsAttention ? context.warnColor.withValues(alpha: 0.6) : context.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text('THIS RECORDING',
                  style: TextStyle(
                      color: context.faintText, fontSize: 11, letterSpacing: 1.2, fontWeight: FontWeight.w600)),
              Spacer(),
              Text(m.member.participantId,
                  style: TextStyle(color: context.faintText, fontSize: 11)),
              SizedBox(width: 8),
            ],
          ),
          SizedBox(height: 6),
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      ctx.isEmpty ? 'Position, meal and feelings not set' : ctx.summary,
                      style: TextStyle(
                          color: ctx.isEmpty ? context.mutedText : context.textColor,
                          fontSize: 14,
                          fontWeight: FontWeight.w500),
                    ),
                    SizedBox(height: 4),
                    Text(
                      active
                          ? 'Logging since ${fmtTime(tracker.startedAt!)} · ${m.org.name}'
                          : needsAttention
                              ? 'Check these before you start recording.'
                              : 'Saved with your next recording.',
                      style: TextStyle(
                          color: active
                              ? context.recordColor
                              : (needsAttention ? context.warnColor : context.faintText),
                          fontSize: 12),
                    ),
                  ],
                ),
              ),
              TextButton(onPressed: onEdit, child: Text(ctx.isEmpty ? 'Set' : 'Change')),
            ],
          ),
        ],
      ),
    );
  }
}
