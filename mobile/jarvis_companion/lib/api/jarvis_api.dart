import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import 'errors.dart';
import 'models.dart';
import 'server_url.dart';

/// Typed client for the JARVIS dashboard API (dashboard/server.py).
///
/// Security properties enforced here, not in the UI:
///  * the base URL passed [parseServerUrl] (https, or http to loopback /
///    emulator host only);
///  * the bearer token travels ONLY in the `Authorization` header, never in
///    a URL, and [_uri] refuses to build a URL containing it;
///  * redirects are never followed (a redirect could downgrade to http);
///  * every request has a timeout.
///
/// There is intentionally no method for approving/denying actions: phone
/// approval is blocked by policy, the Mac HUD is the only approver.
class JarvisApi {
  JarvisApi({
    required http.Client client,
    required Uri baseUri,
    String? token,
    this.timeout = const Duration(seconds: 15),
  })  : _client = client,
        _base = parseServerUrl(baseUri.toString()),
        _token = token;

  final http.Client _client;
  final Uri _base;
  final Duration timeout;
  String? _token;

  Uri get baseUri => _base;
  String? get token => _token;
  bool get hasToken => _token != null && _token!.isNotEmpty;

  // ── auth ──────────────────────────────────────────────────────────────

  /// POST /login `{"pin": key}` → `{"ok": true, "token": "..."}`.
  /// The key is the one-time code shown in the JARVIS "Remote Control"
  /// panel on the Mac. Stores and returns the bearer token.
  Future<String> login(String key) async {
    final pin = key.trim().toUpperCase();
    if (pin.isEmpty) {
      throw const UnauthorizedException('Enter the access key');
    }
    final Map<String, dynamic> j;
    try {
      j = await _send('POST', '/login', body: {'pin': pin}, auth: false);
    } on UnauthorizedException catch (e) {
      throw UnauthorizedException(
          e.message == 'Unauthorized' ? 'Invalid or expired key' : e.message);
    }
    final tok = j['token'];
    if (j['ok'] != true || tok is! String || tok.isEmpty) {
      throw UnauthorizedException(
          (j['error'] as String?) ?? 'Login rejected by server');
    }
    _token = tok;
    return tok;
  }

  /// POST /api/logout `{"forget_device": bool}`. Clears the local token
  /// even if the server call fails.
  Future<void> logout({bool forgetDevice = false}) async {
    try {
      await _send('POST', '/api/logout', body: {'forget_device': forgetDevice});
    } finally {
      _token = null;
    }
  }

  /// POST /api/revoke-devices — revokes EVERY device and session token,
  /// including this one. Clears the local token on success (or 401).
  /// On a network error the token is kept (the revoke may not have run).
  Future<void> revokeAllDevices() async {
    await _send('POST', '/api/revoke-devices', body: const {});
    _token = null;
  }

  // ── reads ─────────────────────────────────────────────────────────────

  /// GET /health (unauthenticated) → `{"status": "ok"}`.
  Future<bool> health() async {
    final j = await _send('GET', '/health', auth: false);
    return j['status'] == 'ok';
  }

  Future<ServerStatus> status() async =>
      ServerStatus.fromJson(await _send('GET', '/api/data/status'));

  Future<Metrics> metrics() async =>
      Metrics.fromJson(await _send('GET', '/api/v1/metrics'));

  /// GET /api/data/tasks?limit=N — raw task rows, newest first.
  Future<ListResult<TaskRow>> tasks({int limit = 100}) async {
    final j = await _send('GET', '/api/data/tasks', query: {'limit': '$limit'});
    return ListResult(itemsOf(j).map(TaskRow.fromJson).toList(),
        error: j['error'] as String?);
  }

  /// GET /api/v1/tasks/progress — planned/running/awaiting_user tasks.
  Future<ListResult<TaskProgress>> activeTasks({int limit = 20}) async {
    final j = await _send('GET', '/api/v1/tasks/progress',
        query: {'limit': '$limit'});
    return ListResult(itemsOf(j).map(TaskProgress.fromJson).toList(),
        error: j['error'] as String?);
  }

  /// GET /api/v1/tasks/{id}
  Future<TaskDetail> taskDetail(int id) async =>
      TaskDetail.fromJson(await _send('GET', '/api/v1/tasks/$id'));

  /// GET /api/data/history?limit=N — dashboard broadcast feed (used as the
  /// notifications list; polled, there is no push service).
  Future<List<FeedEntry>> history({int limit = 100}) async {
    final j =
        await _send('GET', '/api/data/history', query: {'limit': '$limit'});
    return itemsOf(j).map(FeedEntry.fromJson).toList();
  }

  // ── writes (the only two privileged calls the phone may make) ─────────

  /// POST /api/command `{"text": "..."}` → `{"ok": true}`. The command is
  /// queued for the JARVIS session on the Mac, which applies its own
  /// policy/approval gating.
  Future<void> sendCommand(String text) async {
    final t = text.trim();
    if (t.isEmpty) return;
    await _send('POST', '/api/command', body: {'text': t});
  }

  /// POST /api/killswitch `{"action": "trigger"}` → `{"ok":true,"active":true}`.
  /// Trigger only: reset is HUD-only on the server (403).
  Future<bool> triggerKillswitch() async {
    final j = await _send('POST', '/api/killswitch', body: {'action': 'trigger'});
    return j['active'] == true;
  }

  /// POST /api/killswitch `{"action": "status"}` → `{"ok":true,"active":bool}`.
  Future<bool> killswitchActive() async {
    final j = await _send('POST', '/api/killswitch', body: {'action': 'status'});
    return j['active'] == true;
  }

  // ── transport ─────────────────────────────────────────────────────────

  Uri _uri(String path, Map<String, String>? query) {
    final uri = _base.replace(
      path: path,
      queryParameters: (query == null || query.isEmpty) ? null : query,
    );
    final t = _token;
    if (t != null && t.isNotEmpty && uri.toString().contains(t)) {
      // Defence in depth: tokens must never appear in a URL.
      throw StateError('refusing to put a token in a URL');
    }
    return uri;
  }

  Future<Map<String, dynamic>> _send(
    String method,
    String path, {
    Map<String, String>? query,
    Object? body,
    bool auth = true,
  }) async {
    final req = http.Request(method, _uri(path, query))
      ..followRedirects = false
      ..headers['Accept'] = 'application/json';
    if (auth) {
      final t = _token;
      if (t == null || t.isEmpty) throw const NotSignedInException();
      req.headers['Authorization'] = 'Bearer $t';
    }
    if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body); // sets Content-Length (server rejects chunked)
    }

    final http.Response resp;
    try {
      final streamed = await _client.send(req).timeout(timeout);
      resp = await http.Response.fromStream(streamed).timeout(timeout);
    } on TimeoutException {
      throw const ApiTimeoutException();
    } on ApiException {
      rethrow;
    } on http.ClientException catch (e) {
      throw NetworkException(e.message);
    } catch (e) {
      throw NetworkException('Connection failed: ${e.runtimeType}');
    }

    Map<String, dynamic> j = const {};
    if (resp.body.isNotEmpty) {
      try {
        final d = jsonDecode(resp.body);
        if (d is Map) j = d.cast<String, dynamic>();
      } on FormatException {
        if (resp.statusCode >= 200 && resp.statusCode < 300) {
          throw const NetworkException('Server returned a non-JSON response');
        }
      }
    }
    final err = j['error'] is String ? j['error'] as String : null;
    final code = resp.statusCode;
    if (code >= 200 && code < 300) return j;
    if (code == 401) {
      if (auth) _token = null;
      throw UnauthorizedException(err ?? 'Unauthorized');
    }
    if (code == 403) throw ForbiddenException(err ?? 'Forbidden');
    if (code == 429) throw RateLimitedException(err ?? 'Rate limit exceeded');
    if (code >= 300 && code < 400) {
      throw HttpStatusException(code, 'Unexpected redirect (not followed)');
    }
    throw HttpStatusException(code, err ?? 'HTTP $code');
  }
}
