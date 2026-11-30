import 'dart:async';

import 'package:flutter/material.dart';

import '../api/errors.dart';
import '../api/models.dart';
import '../state/session.dart';

/// Notifications/activity: polls GET /api/data/history (the dashboard
/// broadcast feed). No push service is used.
class FeedScreen extends StatefulWidget {
  const FeedScreen({super.key, required this.session, this.pollInterval});
  final SessionController session;
  final Duration? pollInterval;

  @override
  State<FeedScreen> createState() => _FeedScreenState();
}

class _FeedScreenState extends State<FeedScreen> {
  List<FeedEntry> _items = const [];
  String? _error;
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
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final items = await widget.session.run((api) => api.history(limit: 100));
      if (mounted) {
        setState(() {
          _items = items.reversed.toList(); // newest first
          _error = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        children: [
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Text(_error!,
                  style:
                      TextStyle(color: Theme.of(context).colorScheme.error)),
            ),
          if (_items.isEmpty && _error == null)
            const ListTile(title: Text('No activity yet.')),
          for (final e in _items)
            ListTile(
              dense: true,
              leading: Icon(e.type == 'sys'
                  ? Icons.info_outline
                  : Icons.chat_bubble_outline),
              title: Text(e.text.isEmpty ? '(${e.type})' : e.text),
            ),
        ],
      ),
    );
  }
}
