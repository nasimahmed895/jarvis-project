import 'dart:async';

import 'package:flutter/material.dart';

import '../api/errors.dart';
import '../api/models.dart';
import '../state/session.dart';

class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key, required this.session, this.pollInterval});
  final SessionController session;
  final Duration? pollInterval;

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  ServerStatus? _status;
  Metrics? _metrics;
  bool? _stopped;
  String? _error;
  bool _sending = false;
  final _cmd = TextEditingController();
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    final p = widget.pollInterval;
    if (p != null) _timer = Timer.periodic(p, (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    _cmd.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final s = widget.session;
      final st = await s.run((a) => a.status());
      final m = await s.run((a) => a.metrics());
      final ks = await s.run((a) => a.killswitchActive());
      if (!mounted) return;
      setState(() {
        _status = st;
        _metrics = m;
        _stopped = ks;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _send() async {
    final text = _cmd.text.trim();
    if (text.isEmpty) return;
    setState(() => _sending = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      await widget.session.run((a) => a.sendCommand(text));
      _cmd.clear();
      messenger.showSnackBar(
          const SnackBar(content: Text('Command sent to JARVIS.')));
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text('Send failed: ${e.message}')));
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  String _pct(double? v) => v == null ? '—' : '${v.toStringAsFixed(1)}%';

  String _uptime(double s) {
    final d = Duration(seconds: s.round());
    return '${d.inHours}h ${d.inMinutes.remainder(60)}m';
  }

  @override
  Widget build(BuildContext context) {
    final st = _status;
    final m = _metrics;
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null)
            Text(_error!,
                key: const Key('dashboardError'),
                style: TextStyle(color: theme.colorScheme.error)),
          if (_stopped == true)
            Card(
              key: const Key('stoppedBanner'),
              color: theme.colorScheme.errorContainer,
              child: const ListTile(
                leading: Icon(Icons.dangerous),
                title: Text('EMERGENCY STOP is active'),
                subtitle: Text('Resume only from the Mac HUD.'),
              ),
            ),
          Card(
            child: Column(children: [
              ListTile(
                title: const Text('Server'),
                subtitle: Text(st == null
                    ? 'Loading…'
                    : '${st.ip}:${st.port} · TLS ${st.ssl ? 'on' : 'off'}'),
              ),
              if (st != null) ...[
                ListTile(
                    dense: true,
                    title: const Text('Connected clients'),
                    trailing: Text('${st.clients}')),
                ListTile(
                    dense: true,
                    title: const Text('Paired devices'),
                    trailing: Text('${st.devices}')),
                ListTile(
                    dense: true,
                    title: const Text('Queued commands'),
                    trailing: Text('${st.queuedCommands}')),
              ],
            ]),
          ),
          if (m != null)
            Card(
              key: const Key('metricsCard'),
              child: Column(children: [
                ListTile(
                    dense: true,
                    title: const Text('Uptime'),
                    trailing: Text(_uptime(m.uptimeS))),
                ListTile(
                    dense: true,
                    title: const Text('CPU'),
                    trailing: Text(_pct(m.cpuPercent))),
                ListTile(
                    dense: true,
                    title: const Text('RAM'),
                    trailing: Text(_pct(m.ramPercent))),
                ListTile(
                    dense: true,
                    title: const Text('Disk'),
                    trailing: Text(_pct(m.diskPercent))),
              ]),
            ),
          const SizedBox(height: 16),
          TextField(
            key: const Key('commandField'),
            controller: _cmd,
            minLines: 1,
            maxLines: 4,
            decoration: const InputDecoration(
              labelText: 'Command to JARVIS',
              helperText:
                  'Runs through JARVIS policy on the Mac; risky actions still '
                  'need approval on the Mac HUD.',
              helperMaxLines: 3,
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          FilledButton.icon(
            key: const Key('sendCommandButton'),
            onPressed: _sending ? null : _send,
            icon: const Icon(Icons.send),
            label: const Text('Send'),
          ),
        ],
      ),
    );
  }
}
