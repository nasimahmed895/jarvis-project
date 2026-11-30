// Typed views over the JSON returned by dashboard/server.py. Parsers are
// lenient (missing/odd fields fall back to defaults) because several
// endpoints return {"ok": true, "items": [], "error": "..."} on backend
// failure rather than an HTTP error.

int _int(Object? v, [int d = 0]) =>
    v is int ? v : (v is num ? v.toInt() : int.tryParse('$v') ?? d);
int? _intOrNull(Object? v) =>
    v == null ? null : (v is num ? v.toInt() : int.tryParse('$v'));
double _dbl(Object? v, [double d = 0]) =>
    v is num ? v.toDouble() : double.tryParse('$v') ?? d;
double? _dblOrNull(Object? v) =>
    v == null ? null : (v is num ? v.toDouble() : double.tryParse('$v'));
String _str(Object? v, [String d = '']) => v == null ? d : '$v';
String? _strOrNull(Object? v) => v == null ? null : '$v';
Map<String, dynamic> _map(Object? v) =>
    v is Map ? v.cast<String, dynamic>() : const <String, dynamic>{};
List<Map<String, dynamic>> _items(Object? v) => v is List
    ? v.whereType<Map>().map((m) => m.cast<String, dynamic>()).toList()
    : const [];

DateTime? epochToLocal(double? secs) => secs == null
    ? null
    : DateTime.fromMillisecondsSinceEpoch((secs * 1000).round());

/// Status values that the server treats as "waiting for the owner". The
/// phone can only DISPLAY these; approval happens on the Mac HUD.
const String kAwaitingUserStatus = 'awaiting_user';

/// GET /api/data/status
class ServerStatus {
  const ServerStatus({
    required this.serverTime,
    required this.ip,
    required this.port,
    required this.clients,
    required this.history,
    required this.queuedCommands,
    required this.devices,
    required this.ssl,
  });

  factory ServerStatus.fromJson(Map<String, dynamic> j) => ServerStatus(
        serverTime: _dbl(j['server_time']),
        ip: _str(j['ip']),
        port: _int(j['port']),
        clients: _int(j['clients']),
        history: _int(j['history']),
        queuedCommands: _int(j['queued_commands']),
        devices: _int(j['devices']),
        ssl: j['ssl'] == true,
      );

  final double serverTime;
  final String ip;
  final int port;
  final int clients;
  final int history;
  final int queuedCommands;
  final int devices;
  final bool ssl;
}

/// GET /api/v1/metrics
class Metrics {
  const Metrics({
    required this.uptimeS,
    this.cpuPercent,
    this.ramPercent,
    this.diskPercent,
    this.processCount,
    this.error,
  });

  factory Metrics.fromJson(Map<String, dynamic> j) => Metrics(
        uptimeS: _dbl(j['uptime_s']),
        cpuPercent: _dblOrNull(j['cpu_percent']),
        ramPercent: _dblOrNull(_map(j['ram'])['percent']),
        diskPercent: _dblOrNull(_map(j['disk'])['percent']),
        processCount: _intOrNull(j['process_count']),
        error: _strOrNull(j['error']),
      );

  final double uptimeS;
  final double? cpuPercent;
  final double? ramPercent;
  final double? diskPercent;
  final int? processCount;
  final String? error;
}

/// Row of GET /api/v1/tasks/progress (server `_summarise_task`).
class TaskProgress {
  const TaskProgress({
    required this.id,
    required this.goal,
    required this.status,
    required this.done,
    required this.total,
    required this.pct,
    this.updatedAt,
    this.nextStep,
  });

  factory TaskProgress.fromJson(Map<String, dynamic> j) => TaskProgress(
        id: _int(j['id']),
        goal: _str(j['goal']),
        status: _str(j['status']),
        done: _int(j['done']),
        total: _int(j['total']),
        pct: _dbl(j['pct']),
        updatedAt: _dblOrNull(j['updated_at']),
        nextStep: _strOrNull(j['next_step']),
      );

  final int id;
  final String goal;
  final String status;
  final int done;
  final int total;
  final double pct;
  final double? updatedAt;
  final String? nextStep;

  bool get awaitingUser => status == kAwaitingUserStatus;
}

/// Raw `tasks` table row (GET /api/data/tasks items, and `task` in
/// GET /api/v1/tasks/{id}).
class TaskRow {
  const TaskRow({
    required this.id,
    required this.goal,
    required this.status,
    this.createdAt,
    this.updatedAt,
    this.result,
    this.parentId,
    this.replanCount = 0,
  });

  factory TaskRow.fromJson(Map<String, dynamic> j) => TaskRow(
        id: _int(j['id']),
        goal: _str(j['goal']),
        status: _str(j['status']),
        createdAt: _dblOrNull(j['created_at']),
        updatedAt: _dblOrNull(j['updated_at']),
        result: _strOrNull(j['result']),
        parentId: _intOrNull(j['parent_id']),
        replanCount: _int(j['replan_count']),
      );

  final int id;
  final String goal;
  final String status;
  final double? createdAt;
  final double? updatedAt;
  final String? result;
  final int? parentId;
  final int replanCount;

  bool get awaitingUser => status == kAwaitingUserStatus;
}

/// `steps[]` of GET /api/v1/tasks/{id}. `args` is deliberately not exposed
/// to the UI (it may carry message bodies, paths, etc.).
class TaskStep {
  const TaskStep({
    required this.id,
    required this.idx,
    required this.verb,
    required this.tool,
    required this.status,
    this.result,
    this.error,
    this.startedAt,
    this.finishedAt,
  });

  factory TaskStep.fromJson(Map<String, dynamic> j) => TaskStep(
        id: _int(j['id']),
        idx: _int(j['idx']),
        verb: _str(j['verb']),
        tool: _str(j['tool']),
        status: _str(j['status']),
        result: _strOrNull(j['result']),
        error: _strOrNull(j['error']),
        startedAt: _dblOrNull(j['started_at']),
        finishedAt: _dblOrNull(j['finished_at']),
      );

  final int id;
  final int idx;
  final String verb;
  final String tool;
  final String status;
  final String? result;
  final String? error;
  final double? startedAt;
  final double? finishedAt;
}

/// GET /api/v1/tasks/{id}
class TaskDetail {
  const TaskDetail({required this.task, required this.steps});

  factory TaskDetail.fromJson(Map<String, dynamic> j) => TaskDetail(
        task: TaskRow.fromJson(_map(j['task'])),
        steps: _items(j['steps']).map(TaskStep.fromJson).toList(),
      );

  final TaskRow task;
  final List<TaskStep> steps;
}

/// Entry of GET /api/data/history: the dashboard broadcast feed
/// (`{"type": "sys"|..., "text": "..."}` plus optional extra fields).
class FeedEntry {
  const FeedEntry({required this.type, required this.text});

  factory FeedEntry.fromJson(Map<String, dynamic> j) => FeedEntry(
        type: _str(j['type'], 'msg'),
        text: _str(j['text'] ?? j['message'] ?? j['content']),
      );

  final String type;
  final String text;
}

/// A list endpoint result: items plus the server's soft `error` field.
class ListResult<T> {
  const ListResult(this.items, {this.error});
  final List<T> items;
  final String? error;
}

List<Map<String, dynamic>> itemsOf(Map<String, dynamic> j) => _items(j['items']);
