import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

/// In-memory stand-in for dashboard/server.py, built on MockClient. Response
/// shapes mirror the real handlers. Every request is recorded.
class FakeJarvisServer {
  FakeJarvisServer({this.validKey = 'ABC234', this.token = 'tok-SECRET-123'});

  final String validKey;
  final String token;
  bool tokenValid = true;
  bool killswitchActive = false;
  final List<http.Request> requests = [];

  List<Map<String, dynamic>> progress = [
    {
      'id': 7,
      'goal': 'Book dentist appointment',
      'status': 'running',
      'done': 1,
      'total': 3,
      'pct': 33.3,
      'updated_at': 1700000000.0,
      'next_step': 'open_calendar',
    },
    {
      'id': 9,
      'goal': 'Send weekly report email',
      'status': 'awaiting_user',
      'done': 2,
      'total': 3,
      'pct': 66.7,
      'updated_at': 1700000001.0,
      'next_step': 'send_email',
    },
  ];

  List<Map<String, dynamic>> get taskRows => [
        {
          'id': 9,
          'goal': 'Send weekly report email',
          'status': 'awaiting_user',
          'created_at': 1700000000.0,
          'updated_at': 1700000001.0,
          'result': null,
          'parent_id': 4,
          'replan_count': 0,
        },
        {
          'id': 7,
          'goal': 'Book dentist appointment',
          'status': 'running',
          'created_at': 1699999000.0,
          'updated_at': 1700000000.0,
          'result': null,
          'parent_id': null,
          'replan_count': 1,
        },
      ];

  Iterable<http.Request> where(String method, String path) =>
      requests.where((r) => r.method == method && r.url.path == path);

  http.Response _json(Object body, [int status = 200]) => http.Response(
      jsonEncode(body), status,
      headers: {'content-type': 'application/json'});

  bool _authed(http.Request r) =>
      tokenValid && r.headers['Authorization'] == 'Bearer $token';

  MockClient client() => MockClient((req) async {
        requests.add(req);
        final p = req.url.path;
        final body = req.body.isEmpty ? null : jsonDecode(req.body);
        if (req.method == 'GET' && p == '/health') {
          return _json({'status': 'ok'});
        }
        if (req.method == 'POST' && p == '/login') {
          final pin = (body is Map ? '${body['pin'] ?? ''}' : '').toUpperCase();
          if (pin == validKey) return _json({'ok': true, 'token': token});
          return _json({'ok': false, 'error': 'Invalid or expired key'}, 401);
        }
        if (!_authed(req)) return _json({'error': 'Unauthorized'}, 401);
        switch ((req.method, p)) {
          case ('POST', '/api/logout'):
            tokenValid = false;
            return _json({'ok': true});
          case ('POST', '/api/revoke-devices'):
            tokenValid = false;
            return _json({
              'ok': true,
              'revoked': 1,
              'sessions_revoked': 1,
              'sockets_closed': 0
            });
          case ('POST', '/api/command'):
            return _json({'ok': true});
          case ('POST', '/api/killswitch'):
            final action = body is Map ? '${body['action'] ?? 'trigger'}' : 'trigger';
            if (action == 'status') {
              return _json({'ok': true, 'active': killswitchActive});
            }
            if (action != 'trigger') {
              return _json({'error': 'reset is only possible on the HUD'}, 403);
            }
            killswitchActive = true;
            return _json({'ok': true, 'active': true});
          case ('GET', '/api/data/status'):
            return _json({
              'ok': true,
              'server_time': 1700000000.0,
              'ip': '192.168.1.5',
              'port': 8000,
              'clients': 1,
              'history': 3,
              'queued_commands': 0,
              'devices': 1,
              'uploads_dir': '/x',
              'ssl': true,
            });
          case ('GET', '/api/v1/metrics'):
            return _json({
              'uptime_s': 3725.0,
              'cpu_percent': 12.5,
              'ram': {'percent': 40.0, 'used_mb': 4000, 'total_mb': 10000},
              'disk': {'percent': 55.5, 'used_gb': 100.0, 'total_gb': 180.0},
              'process_count': 300,
            });
          case ('GET', '/api/data/tasks'):
            return _json({'ok': true, 'items': taskRows});
          case ('GET', '/api/v1/tasks/progress'):
            return _json({'ok': true, 'items': progress});
          case ('GET', '/api/data/history'):
            return _json({
              'ok': true,
              'items': [
                {'type': 'sys', 'text': 'Remote connection established.'},
                {'type': 'jarvis', 'text': 'Good evening.'},
              ]
            });
        }
        if (req.method == 'GET' && p.startsWith('/api/v1/tasks/')) {
          final id = int.tryParse(p.split('/').last);
          final row = taskRows.where((t) => t['id'] == id).firstOrNull;
          if (row == null) return _json({'error': 'Not found'}, 404);
          return _json({
            'ok': true,
            'task': row,
            'steps': [
              {
                'id': 70,
                'task_id': id,
                'idx': 0,
                'verb': 'draft_email',
                'tool': 'email',
                'args': {'to': 'boss@example.com'},
                'deps': [],
                'verify': null,
                'status': 'done',
                'result': 'ok',
                'error': null,
                'started_at': 1.0,
                'finished_at': 2.0,
              },
              {
                'id': 71,
                'task_id': id,
                'idx': 1,
                'verb': 'send_email',
                'tool': 'email',
                'args': {},
                'deps': [70],
                'verify': null,
                'status': 'planned',
                'result': null,
                'error': null,
                'started_at': null,
                'finished_at': null,
              },
            ],
          });
        }
        return _json({'error': 'Not found'}, 404);
      });
}
