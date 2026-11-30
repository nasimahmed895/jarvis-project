import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/api/errors.dart';
import 'package:jarvis_companion/api/jarvis_api.dart';
import 'package:jarvis_companion/api/server_url.dart';

import 'fake_server.dart';

void main() {
  group('parseServerUrl', () {
    test('accepts https and strips trailing slash', () {
      expect(parseServerUrl('https://mac.example:8000/').toString(),
          'https://mac.example:8000');
    });

    test('bare host defaults to https', () {
      expect(parseServerUrl('mac.local:8000').scheme, 'https');
    });

    for (final ok in [
      'http://127.0.0.1:8000',
      'http://localhost:8000',
      'http://10.0.2.2:8000',
      'http://[::1]:8000',
    ]) {
      test('allows local cleartext $ok', () {
        expect(parseServerUrl(ok).scheme, 'http');
      });
    }

    for (final bad in [
      'http://192.168.1.5:8000',
      'http://mac.local:8000',
      'http://example.com',
      'http://127.0.0.1.evil.com',
      'http://localhost.evil.com',
    ]) {
      test('refuses plain http to non-local host $bad', () {
        expect(() => parseServerUrl(bad), throwsA(isA<InsecureUrlException>()));
      });
    }

    for (final bad in [
      '',
      'ftp://mac.local',
      'ws://mac.local',
      'https://user:pw@mac.local',
      'https://mac.local/?token=x',
      'https://mac.local/#x',
      'https://mac.local/some/path',
    ]) {
      test('refuses malformed/unsafe "$bad"', () {
        expect(() => parseServerUrl(bad), throwsA(isA<InsecureUrlException>()));
      });
    }
  });

  group('JarvisApi', () {
    late FakeJarvisServer server;
    late JarvisApi api;

    setUp(() {
      server = FakeJarvisServer();
      api = JarvisApi(
          client: server.client(), baseUri: Uri.parse('https://mac.test:8000'));
    });

    test('constructor refuses http to a non-local host (no request made)', () {
      expect(
          () => JarvisApi(
              client: server.client(),
              baseUri: Uri.parse('http://192.168.1.5:8000')),
          throwsA(isA<InsecureUrlException>()));
      expect(server.requests, isEmpty);
    });

    test('login success: POST /login {"pin"} uppercased, token stored', () async {
      final tok = await api.login(' abc234 ');
      expect(tok, server.token);
      expect(api.token, server.token);
      final r = server.where('POST', '/login').single;
      expect(jsonDecode(r.body), {'pin': 'ABC234'});
      expect(r.headers['Authorization'], isNull);
      expect(r.headers['Content-Type'], startsWith('application/json'));
      expect(r.url.toString(), 'https://mac.test:8000/login');
    });

    test('login failure: 401 -> UnauthorizedException with server message',
        () async {
      await expectLater(
          api.login('WRONG1'),
          throwsA(isA<UnauthorizedException>().having(
              (e) => e.message, 'message', 'Invalid or expired key')));
      expect(api.hasToken, isFalse);
    });

    test('authed call before login throws NotSignedIn without I/O', () async {
      await expectLater(api.status(), throwsA(isA<NotSignedInException>()));
      expect(server.requests, isEmpty);
    });

    test('every authed request carries Bearer header and no token in URL',
        () async {
      await api.login(server.validKey);
      await api.status();
      await api.metrics();
      await api.tasks(limit: 5);
      await api.activeTasks();
      await api.taskDetail(9);
      await api.history();
      await api.sendCommand('what time is it');
      await api.killswitchActive();
      await api.triggerKillswitch();
      await api.logout();

      final authed = server.requests.where((r) => r.url.path != '/login');
      expect(authed.length, 10);
      for (final r in server.requests) {
        expect(r.url.toString(), isNot(contains(server.token)),
            reason: 'token leaked into ${r.url}');
        expect(r.url.scheme, 'https');
        expect(r.followRedirects, isFalse);
      }
      for (final r in authed) {
        expect(r.headers['Authorization'], 'Bearer ${server.token}',
            reason: r.url.path);
      }
      // the only query parameter ever sent is "limit"
      for (final r in server.requests) {
        expect(r.url.queryParameters.keys.toSet().difference({'limit'}),
            isEmpty);
      }
    });

    test('request bodies match server.py shapes', () async {
      await api.login(server.validKey);
      await api.sendCommand('  open safari  ');
      await api.triggerKillswitch();
      await api.killswitchActive();
      await api.logout(forgetDevice: true);
      expect(jsonDecode(server.where('POST', '/api/command').single.body),
          {'text': 'open safari'});
      final ks = server.where('POST', '/api/killswitch').toList();
      expect(jsonDecode(ks[0].body), {'action': 'trigger'});
      expect(jsonDecode(ks[1].body), {'action': 'status'});
      expect(jsonDecode(server.where('POST', '/api/logout').single.body),
          {'forget_device': true});
      expect(api.hasToken, isFalse);
    });

    test('blank command sends nothing', () async {
      await api.login(server.validKey);
      await api.sendCommand('   ');
      expect(server.where('POST', '/api/command'), isEmpty);
    });

    test('401 on authed call -> UnauthorizedException and token cleared',
        () async {
      await api.login(server.validKey);
      server.tokenValid = false;
      await expectLater(api.status(), throwsA(isA<UnauthorizedException>()));
      expect(api.hasToken, isFalse);
    });

    test('revokeAllDevices posts and clears token', () async {
      await api.login(server.validKey);
      await api.revokeAllDevices();
      expect(server.where('POST', '/api/revoke-devices'), hasLength(1));
      expect(api.hasToken, isFalse);
    });

    test('parses task detail and progress', () async {
      await api.login(server.validKey);
      final d = await api.taskDetail(9);
      expect(d.task.goal, 'Send weekly report email');
      expect(d.task.awaitingUser, isTrue);
      expect(d.task.parentId, 4);
      expect(d.steps.map((s) => s.verb), ['draft_email', 'send_email']);
      final p = await api.activeTasks();
      expect(p.items.first.pct, 33.3);
      expect(p.items.first.nextStep, 'open_calendar');
      final m = await api.metrics();
      expect(m.ramPercent, 40.0);
      final st = await api.status();
      expect(st.ssl, isTrue);
      expect(st.port, 8000);
    });

    test('404 -> HttpStatusException', () async {
      await api.login(server.validKey);
      await expectLater(api.taskDetail(12345),
          throwsA(isA<HttpStatusException>().having((e) => e.statusCode, 'code', 404)));
    });

    test('redirect is not followed and is an error', () async {
      final a = JarvisApi(
        client: MockClient((r) async => http.Response('', 302,
            headers: {'location': 'http://evil.example/login'})),
        baseUri: Uri.parse('https://mac.test'),
      );
      await expectLater(a.health(), throwsA(isA<HttpStatusException>()));
    });

    test('429 -> RateLimitedException', () async {
      final a = JarvisApi(
        client: MockClient((r) async =>
            http.Response('{"error":"Rate limit exceeded"}', 429)),
        baseUri: Uri.parse('https://mac.test'),
      );
      await expectLater(a.health(), throwsA(isA<RateLimitedException>()));
    });

    test('timeout -> ApiTimeoutException', () async {
      final a = JarvisApi(
        client: MockClient((r) => Completer<http.Response>().future),
        baseUri: Uri.parse('https://mac.test'),
        timeout: const Duration(milliseconds: 50),
      );
      await expectLater(a.health(), throwsA(isA<ApiTimeoutException>()));
    });

    test('socket failure -> NetworkException', () async {
      final a = JarvisApi(
        client: MockClient((r) async => throw http.ClientException('refused')),
        baseUri: Uri.parse('https://mac.test'),
      );
      await expectLater(a.health(), throwsA(isA<NetworkException>()));
    });
  });

  group('approval boundary (static)', () {
    // Phone approval is blocked by policy. The client source must not
    // reference any approval endpoint nor offer approve/deny controls.
    final files = Directory('lib')
        .listSync(recursive: true)
        .whereType<File>()
        .where((f) => f.path.endsWith('.dart'))
        .toList();

    test('lib/ has dart sources', () => expect(files, isNotEmpty));

    test('no approval endpoint or approve/deny action in lib/', () {
      final endpoint = RegExp(r'''['"]/[^'"]*(approv|deny|reject)''',
          caseSensitive: false);
      final control = RegExp(
          r'''Text\(\s*['"](approve|deny|reject|allow)\b''',
          caseSensitive: false);
      final method = RegExp(r'\b(approve|deny|reject)\w*\s*\(',
          caseSensitive: false);
      for (final f in files) {
        final src = f.readAsStringSync();
        expect(endpoint.hasMatch(src), isFalse, reason: f.path);
        expect(control.hasMatch(src), isFalse, reason: f.path);
        expect(method.hasMatch(src), isFalse, reason: f.path);
      }
    });
  });
}
