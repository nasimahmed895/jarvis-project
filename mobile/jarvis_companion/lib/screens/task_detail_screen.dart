import 'package:flutter/material.dart';

import '../api/errors.dart';
import '../api/models.dart';
import '../state/session.dart';
import 'approval_notice.dart';

/// GET /api/v1/tasks/{id}: task row + steps. Read-only.
class TaskDetailScreen extends StatefulWidget {
  const TaskDetailScreen(
      {super.key, required this.session, required this.taskId});
  final SessionController session;
  final int taskId;

  @override
  State<TaskDetailScreen> createState() => _TaskDetailScreenState();
}

class _TaskDetailScreenState extends State<TaskDetailScreen> {
  TaskDetail? _detail;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d =
          await widget.session.run((api) => api.taskDetail(widget.taskId));
      if (mounted) {
        setState(() {
          _detail = d;
          _error = null;
        });
      }
    } on UnauthorizedException {
      if (mounted) Navigator.of(context).popUntil((r) => r.isFirst);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  IconData _icon(String status) => switch (status) {
        'done' => Icons.check_circle,
        'running' => Icons.autorenew,
        'failed' => Icons.error,
        'cancelled' => Icons.cancel,
        _ => Icons.radio_button_unchecked,
      };

  @override
  Widget build(BuildContext context) {
    final d = _detail;
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: Text('Task #${widget.taskId}')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (_error != null)
              Text(_error!,
                  key: const Key('taskDetailError'),
                  style: TextStyle(color: theme.colorScheme.error)),
            if (d == null && _error == null) const LinearProgressIndicator(),
            if (d != null) ...[
              Text(d.task.goal, style: theme.textTheme.titleMedium),
              const SizedBox(height: 8),
              Text('Status: ${d.task.status}'
                  '${d.task.parentId != null ? ' · subtask of #${d.task.parentId}' : ''}'
                  '${d.task.replanCount > 0 ? ' · replanned ${d.task.replanCount}x' : ''}'),
              if (d.task.awaitingUser) ...[
                const SizedBox(height: 8),
                const ApprovalNotice(),
              ],
              if (d.task.result != null) ...[
                const SizedBox(height: 8),
                Text('Result: ${d.task.result}'),
              ],
              const Divider(height: 32),
              Text('Steps (${d.steps.length})',
                  style: theme.textTheme.titleSmall),
              for (final s in d.steps)
                ListTile(
                  key: Key('step-${s.id}'),
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(_icon(s.status)),
                  title: Text('${s.idx + 1}. ${s.verb}'),
                  subtitle: Text([
                    '${s.tool} · ${s.status}',
                    if (s.error != null) 'error: ${s.error}',
                  ].join('\n')),
                ),
            ],
          ],
        ),
      ),
    );
  }
}
