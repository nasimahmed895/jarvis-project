import 'package:flutter/material.dart';

import '../state/session.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, required this.session});
  final SessionController session;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  late final TextEditingController _url;
  final _key = TextEditingController();
  String? _error;

  @override
  void initState() {
    super.initState();
    _url = TextEditingController(text: widget.session.lastServerUrl ?? '');
  }

  @override
  void dispose() {
    _url.dispose();
    _key.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    setState(() => _error = null);
    final err = await widget.session.login(_url.text, _key.text);
    if (!mounted) return;
    if (err != null) {
      setState(() => _error = err);
    } else {
      _key.clear();
    }
  }

  @override
  Widget build(BuildContext context) {
    final busy = widget.session.status == SessionStatus.signingIn;
    final notice = widget.session.message;
    return Scaffold(
      appBar: AppBar(title: const Text('JARVIS Companion')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            if (notice != null)
              Card(
                key: const Key('sessionNotice'),
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Text(notice),
                ),
              ),
            const SizedBox(height: 8),
            TextField(
              key: const Key('serverUrlField'),
              controller: _url,
              keyboardType: TextInputType.url,
              autocorrect: false,
              enabled: !busy,
              decoration: const InputDecoration(
                labelText: 'Server address',
                hintText: 'https://your-mac.local:8000',
                helperText:
                    'https only. http allowed for 127.0.0.1 / localhost / 10.0.2.2',
                helperMaxLines: 2,
              ),
            ),
            const SizedBox(height: 16),
            TextField(
              key: const Key('accessKeyField'),
              controller: _key,
              obscureText: true,
              autocorrect: false,
              enableSuggestions: false,
              enabled: !busy,
              textCapitalization: TextCapitalization.characters,
              decoration: const InputDecoration(
                labelText: 'Access key',
                helperText:
                    'One-time key from "Remote Control" in JARVIS on the Mac',
                helperMaxLines: 2,
              ),
              onSubmitted: (_) => busy ? null : _submit(),
            ),
            const SizedBox(height: 24),
            FilledButton(
              key: const Key('loginButton'),
              onPressed: busy ? null : _submit,
              child: busy
                  ? const SizedBox(
                      height: 18,
                      width: 18,
                      child: CircularProgressIndicator(strokeWidth: 2))
                  : const Text('Sign in'),
            ),
            if (_error != null) ...[
              const SizedBox(height: 16),
              Text(
                _error!,
                key: const Key('loginError'),
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
