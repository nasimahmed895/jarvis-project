import 'package:flutter/material.dart';

import '../api/errors.dart';
import '../api/models.dart';
import '../state/session.dart';
import 'approval_notice.dart';
import 'task_detail_screen.dart';

/// Active goals/agents (GET /api/v1/tasks/progress) and recent tasks
/// (GET /api/data/tasks). Tasks in `awaiting_user` are listed read-only
/// under "Waiting for approval" with "Approve on the Mac HUD".
class TasksScreen extends StatefulWidget {
  const TasksScreen({super.key, required this.session});
  final SessionController session;

  @override
  State<TasksScreen> createState() => _TasksScreenState();
}

class _TasksScreenState extends State<TasksScreen> {
  List<TaskProgress> _active = const [];
  List<TaskRow> _recent = const [];
  String? _error;
  bool _loaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final a = await widget.session.run((api) => api.activeTasks());
      final r = await widget.session.run((api) => api.tasks(limit: 50));
      if (!mounted) return;
      setState(() {
        _active = a.items;
        _recent = r.items;
        _error = a.error ?? r.error;
        _loaded = true;
      });
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.message;
          _loaded = true;
        });
      }
    }
  }

  void _open(int id) {
    Navigator.of(context).push(MaterialPageRoute<void>(
      builder: (_) => TaskDetailScreen(session: widget.session, taskId: id),
    ));
  }

  @override
  Widget build(BuildContext context) {
    final waiting = _active.where((t) => t.awaitingUser).toList();
    final running = _active.where((t) => !t.awaitingUser).toList();
    final theme = Theme.of(context);
    Widget header(String s) => Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
          child: Text(s, style: theme.textTheme.titleSmall),
        );
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        children: [
          if (!_loaded) const LinearProgressIndicator(),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Text(_error!,
                  key: const Key('tasksError'),
                  style: TextStyle(color: theme.colorScheme.error)),
            ),
          if (waiting.isNotEmpty) ...[
            header('Waiting for approval'),
            for (final t in waiting)
              ListTile(
                key: Key('waiting-${t.id}'),
                leading: const Icon(Icons.hourglass_top),
                title: Text(t.goal.isEmpty ? 'Task #${t.id}' : t.goal),
                subtitle: const ApprovalNotice(),
                onTap: () => _open(t.id),
              ),
          ],
          header('Active goals & agents'),
          if (_loaded && running.isEmpty)
            const ListTile(title: Text('Nothing running.')),
          for (final t in running)
            ListTile(
              key: Key('active-${t.id}'),
              title: Text(t.goal.isEmpty ? 'Task #${t.id}' : t.goal),
              subtitle: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const SizedBox(height: 4),
                  LinearProgressIndicator(value: t.pct / 100),
                  const SizedBox(height: 4),
                  Text('${t.status} · ${t.done}/${t.total} steps'
                      '${t.nextStep != null ? ' · next: ${t.nextStep}' : ''}'),
                ],
              ),
              onTap: () => _open(t.id),
            ),
          header('Recent tasks'),
          for (final t in _recent)
            ListTile(
              key: Key('task-${t.id}'),
              dense: true,
              title: Text(t.goal.isEmpty ? 'Task #${t.id}' : t.goal,
                  maxLines: 2, overflow: TextOverflow.ellipsis),
              subtitle: t.awaitingUser
                  ? const ApprovalNotice()
                  : Text(t.parentId != null
                      ? '${t.status} · subtask of #${t.parentId}'
                      : t.status),
              trailing: Text('#${t.id}'),
              onTap: () => _open(t.id),
            ),
        ],
      ),
    );
  }
}
