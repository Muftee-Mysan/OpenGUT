import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';

import 'study_models.dart';
import 'study_service.dart';
import 'study_theme.dart';


/// Shows, in order: sign in -> join or create a study -> the app.
class StudyGate extends StatefulWidget {
  final Widget Function(Membership membership) builder;

  const StudyGate({super.key, required this.builder});

  @override
  State<StudyGate> createState() => _StudyGateState();
}

class _StudyGateState extends State<StudyGate> {
  final _service = StudyService.instance;
  late final StreamSubscription<User?> _authSub;
  User? _user;
  bool _authKnown = false;
  Stream<Membership?>? _membership;

  @override
  void initState() {
    super.initState();
    _authSub = _service.authChanges().listen((u) {
      setState(() {
        _authKnown = true;
        if (u?.uid != _user?.uid) _membership = u == null ? null : _service.membership(u.uid);
        _user = u;
      });
    });
  }

  @override
  void dispose() {
    _authSub.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!_authKnown) return const _Loading();
    if (_user == null) return const LoginScreen();

    return StreamBuilder<Membership?>(
      stream: _membership,
      builder: (context, snap) {
        if (snap.hasError) {
          return _Message(
            icon: Icons.cloud_off,
            title: 'Could not load your study',
            text: '${snap.error}',
          );
        }
        if (snap.connectionState == ConnectionState.waiting) return const _Loading();
        final m = snap.data;
        if (m == null) return const OrgSetupScreen();
        return widget.builder(m);
      },
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Sign in / create account
// ─────────────────────────────────────────────────────────────────────────────
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _email = TextEditingController();
  final _password = TextEditingController();
  bool _newAccount = false;
  bool _busy = false;
  bool _showPassword = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_form.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_newAccount) {
        await StudyService.instance.signUp(_name.text, _email.text, _password.text);
      } else {
        await StudyService.instance.signIn(_email.text, _password.text);
      }
    } catch (e) {
      if (mounted) setState(() => _error = StudyService.authMessage(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _forgotPassword() async {
    if (_email.text.trim().isEmpty) {
      setState(() => _error = 'Type your email above first.');
      return;
    }
    try {
      await StudyService.instance.resetPassword(_email.text);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Password reset email sent. Check your inbox.')),
      );
    } catch (e) {
      setState(() => _error = StudyService.authMessage(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Study')),
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: 420),
              child: Form(
                key: _form,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Icon(Icons.graphic_eq, size: 56, color: context.okColor),
                    SizedBox(height: 12),
                    Text('OpenGUT study',
                        textAlign: TextAlign.center,
                        style: TextStyle(color: context.textColor, fontSize: 26, fontWeight: FontWeight.w700)),
                    SizedBox(height: 4),
                    Text(_newAccount ? 'Create your account' : 'Sign in to continue',
                        textAlign: TextAlign.center,
                        style: TextStyle(color: context.mutedText)),
                    SizedBox(height: 28),
                    if (_newAccount) ...[
                      TextFormField(
                        controller: _name,
                        textCapitalization: TextCapitalization.words,
                        decoration: InputDecoration(
                            labelText: 'Your name', prefixIcon: Icon(Icons.person_outline)),
                        validator: (v) => (v ?? '').trim().isEmpty ? 'Enter your name' : null,
                      ),
                      SizedBox(height: 12),
                    ],
                    TextFormField(
                      controller: _email,
                      keyboardType: TextInputType.emailAddress,
                      autofillHints: [AutofillHints.email],
                      decoration:
                          InputDecoration(labelText: 'Email', prefixIcon: Icon(Icons.email_outlined)),
                      validator: (v) => (v ?? '').contains('@') ? null : 'Enter a valid email',
                    ),
                    SizedBox(height: 12),
                    TextFormField(
                      controller: _password,
                      obscureText: !_showPassword,
                      decoration: InputDecoration(
                        labelText: 'Password',
                        prefixIcon: Icon(Icons.lock_outline),
                        suffixIcon: IconButton(
                          icon: Icon(_showPassword ? Icons.visibility_off : Icons.visibility),
                          onPressed: () => setState(() => _showPassword = !_showPassword),
                        ),
                      ),
                      validator: (v) =>
                          (v ?? '').length < 6 ? 'At least 6 characters' : null,
                      onFieldSubmitted: (_) => _submit(),
                    ),
                    if (_error != null) ...[
                      SizedBox(height: 12),
                      Text(_error!, style: TextStyle(color: context.recordColor)),
                    ],
                    SizedBox(height: 20),
                    FilledButton(
                      onPressed: _busy ? null : _submit,
                      style: FilledButton.styleFrom(
                        backgroundColor: context.colors.primary,
                        foregroundColor: context.colors.onPrimary,
                        padding: EdgeInsets.symmetric(vertical: 14),
                      ),
                      child: _busy
                          ? SizedBox(
                              width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                          : Text(_newAccount ? 'Create account' : 'Sign in',
                              style: TextStyle(fontSize: 16)),
                    ),
                    if (!_newAccount)
                      TextButton(onPressed: _forgotPassword, child: Text('Forgot password?')),
                    SizedBox(height: 8),
                    TextButton(
                      onPressed: () => setState(() {
                        _newAccount = !_newAccount;
                        _error = null;
                      }),
                      child: Text(_newAccount
                          ? 'Already have an account? Sign in'
                          : 'New here? Create an account'),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Join a study with a code, or start one as supervisor
// ─────────────────────────────────────────────────────────────────────────────
class OrgSetupScreen extends StatefulWidget {
  const OrgSetupScreen({super.key});

  @override
  State<OrgSetupScreen> createState() => _OrgSetupScreenState();
}

class _OrgSetupScreenState extends State<OrgSetupScreen> {
  final _code = TextEditingController();
  final _orgName = TextEditingController();
  bool _consent = false;
  bool _busy = false;
  bool _showCreate = false;
  String? _error;

  @override
  void dispose() {
    _code.dispose();
    _orgName.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
      // StudyGate switches to the app when the membership arrives.
    } catch (e) {
      if (mounted) {
        setState(() => _error = '$e'.replaceFirst('Exception: ', ''));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final user = StudyService.instance.user;
    final name = (user?.displayName?.isNotEmpty ?? false) ? user!.displayName! : (user?.email ?? '');

    return Scaffold(
      appBar: AppBar(
        title: Text('Join a study'),
        actions: [
          TextButton(
            onPressed: () => StudyService.instance.signOut(),
            child: Text('Sign out'),
          ),
        ],
      ),
      body: ListView(
        padding: EdgeInsets.all(20),
        children: [
          Text('Hi $name', style: TextStyle(color: context.textColor, fontSize: 20, fontWeight: FontWeight.w600)),
          SizedBox(height: 4),
          Text('Enter the study code your researcher gave you.',
              style: TextStyle(color: context.mutedText)),
          SizedBox(height: 16),
          _box(
            Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: _code,
                  textCapitalization: TextCapitalization.characters,
                  maxLength: 6,
                  style: TextStyle(fontSize: 22, letterSpacing: 6, fontWeight: FontWeight.w600),
                  textAlign: TextAlign.center,
                  decoration: InputDecoration(labelText: 'Study code', counterText: ''),
                  onChanged: (_) => setState(() {}),
                ),
                SizedBox(height: 12),
                CheckboxListTile(
                  value: _consent,
                  onChanged: (v) => setState(() => _consent = v ?? false),
                  contentPadding: EdgeInsets.zero,
                  controlAffinity: ListTileControlAffinity.leading,
                  title: Text(
                    'I agree to take part. My recordings and the details I enter '
                    '(times, position, meals, feelings) are shared with the study '
                    'researchers under a participant ID.',
                    style: TextStyle(color: context.mutedText, fontSize: 13),
                  ),
                ),
                SizedBox(height: 8),
                FilledButton(
                  onPressed: (_busy || !_consent || _code.text.trim().length < 6)
                      ? null
                      : () => _run(() => StudyService.instance.joinOrganization(_code.text)),
                  style: FilledButton.styleFrom(
                      backgroundColor: context.colors.primary,
                      foregroundColor: context.colors.onPrimary,
                      padding: EdgeInsets.symmetric(vertical: 14)),
                  child: Text('Join study'),
                ),
              ],
            ),
          ),
          if (_error != null) ...[
            SizedBox(height: 12),
            Text(_error!, style: TextStyle(color: context.recordColor)),
          ],
          SizedBox(height: 28),
          if (!_showCreate)
            TextButton.icon(
              onPressed: () => setState(() => _showCreate = true),
              icon: Icon(Icons.admin_panel_settings_outlined),
              label: Text('I am a researcher: start a new study'),
            )
          else
            _box(
              Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text('Start a new study',
                      style: TextStyle(color: context.textColor, fontSize: 16, fontWeight: FontWeight.w600)),
                  SizedBox(height: 4),
                  Text(
                    'You become its owner and get a code for participants to join. '
                    'You will see everyone\'s recording logs.',
                    style: TextStyle(color: context.mutedText, fontSize: 13),
                  ),
                  SizedBox(height: 12),
                  TextField(
                    controller: _orgName,
                    textCapitalization: TextCapitalization.words,
                    decoration: InputDecoration(labelText: 'Study name, e.g. OpenGUT Pilot 2027'),
                    onChanged: (_) => setState(() {}),
                  ),
                  SizedBox(height: 12),
                  OutlinedButton(
                    onPressed: (_busy || _orgName.text.trim().isEmpty)
                        ? null
                        : () => _run(() => StudyService.instance.createOrganization(_orgName.text)),
                    child: Text('Create study'),
                  ),
                ],
              ),
            ),
          if (_busy) ...[
            SizedBox(height: 20),
            Center(child: CircularProgressIndicator()),
          ],
        ],
      ),
    );
  }

  Widget _box(Widget child) => Container(
        padding: EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: context.cardColor,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: context.borderColor),
        ),
        child: child,
      );
}

// ─────────────────────────────────────────────────────────────────────────────

class _Loading extends StatelessWidget {
  const _Loading();

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(),
        body: Center(child: CircularProgressIndicator(color: context.okColor)),
      );
}

class _Message extends StatelessWidget {
  final IconData icon;
  final String title;
  final String text;

  const _Message({required this.icon, required this.title, required this.text});

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(),
        body: Center(
          child: Padding(
            padding: EdgeInsets.all(32),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(icon, size: 56, color: context.faintText),
                SizedBox(height: 16),
                Text(title,
                    style: TextStyle(color: context.textColor, fontSize: 18, fontWeight: FontWeight.w600)),
                SizedBox(height: 8),
                Text(text, textAlign: TextAlign.center, style: TextStyle(color: context.mutedText)),
                SizedBox(height: 20),
                TextButton(
                    onPressed: () => StudyService.instance.signOut(), child: Text('Sign out')),
              ],
            ),
          ),
        ),
      );
}
