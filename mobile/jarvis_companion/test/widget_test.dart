import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/app.dart';
import 'package:jarvis_companion/screens/approval_notice.dart';
import 'package:jarvis_companion/state/credential_store.dart';
import 'package:jarvis_companion/state/session.dart';

import 'fake_server.dart';

const _url = 'https://mac.test:8000';

class _Harness {
  _Harness() {
    session = SessionController(clientFactory: server.client, store: store);
  }
  final server = FakeJarvisServer();
  final store = MemoryCredentialStore();
  late final SessionController session;
}

Future<_Harness> _pumpApp(WidgetTester tester, {bool signedIn = false}) async {
  final h = _Harness();
  if (signedIn) {
    await h.store.write(StoredSession(serverUrl: _url, token: h.server.token));
  }
  await h.session.restore();
  await tester.pumpWidget(JarvisCompanionApp(session: h.session, pollInterval: null));
  await tester.pumpAndSettle();
  return h;
}

Future<void> _login(WidgetTester tester, String url, String key) async {
  await tester.enterText(find.byKey(const Key('serverUrlField')), url);
  await tester.enterText(find.byKey(const Key('accessKeyField')), key);
  await tester.tap(find.byKey(const Key('loginButton')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('login success shows dashboard and persists token',
      (tester) async {
    final h = await _pumpApp(tester);
    expect(find.byKey(const Key('loginButton')), findsOneWidget);

    await _login(tester, _url, 'abc234');

    expect(find.byKey(const Key('loginButton')), findsNothing);
    expect(find.byKey(const Key('emergencyStopButton')), findsOneWidget);
    expect(find.text('192.168.1.5:8000 · TLS on'), findsOneWidget);
    expect(find.byKey(const Key('metricsCard')), findsOneWidget);
    final stored = await h.store.read();
    expect(stored?.token, h.server.token);
    expect(stored?.serverUrl, _url);
    // dashboard calls carried the header, never the token in the URL
    for (final r in h.server.requests) {
      expect(r.url.toString(), isNot(contains(h.server.token)));
      if (r.url.path != '/login') {
        expect(r.headers['Authorization'], 'Bearer ${h.server.token}');
      }
    }
  });

  testWidgets('login failure shows server error and stays on login',
      (tester) async {
    final h = await _pumpApp(tester);
    await _login(tester, _url, 'WRONG9');
    expect(find.text('Invalid or expired key'), findsOneWidget);
    expect(find.byKey(const Key('loginButton')), findsOneWidget);
    expect(await h.store.read(), isNull);
  });

  testWidgets('plain http to a non-local host is refused before any request',
      (tester) async {
    final h = await _pumpApp(tester);
    await _login(tester, 'http://192.168.1.5:8000', 'ABC234');
    expect(find.byKey(const Key('loginError')), findsOneWidget);
    expect(find.textContaining('Plain http is only allowed'), findsOneWidget);
    expect(h.server.requests, isEmpty);
  });

  testWidgets('http to the emulator host alias is allowed', (tester) async {
    final h = await _pumpApp(tester);
    await _login(tester, 'http://10.0.2.2:8000', 'ABC234');
    expect(find.byKey(const Key('emergencyStopButton')), findsOneWidget);
    expect(h.server.requests.first.url.toString(), 'http://10.0.2.2:8000/login');
  });

  testWidgets('401 from server returns to login with a notice',
      (tester) async {
    final h = _Harness();
    h.server.tokenValid = false; // stored token was revoked server-side
    await h.store.write(StoredSession(serverUrl: _url, token: h.server.token));
    await h.session.restore();
    await tester.pumpWidget(JarvisCompanionApp(session: h.session, pollInterval: null));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('loginButton')), findsOneWidget);
    expect(find.byKey(const Key('sessionNotice')), findsOneWidget);
    expect(find.textContaining('Session expired or revoked'), findsOneWidget);
    expect(await h.store.read(), isNull);
  });

  testWidgets('emergency stop requires confirmation', (tester) async {
    final h = await _pumpApp(tester, signedIn: true);
    int triggers() => h.server
        .where('POST', '/api/killswitch')
        .where((r) => jsonDecode(r.body)['action'] == 'trigger')
        .length;

    await tester.tap(find.byKey(const Key('emergencyStopButton')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('killswitchDialog')), findsOneWidget);
    expect(triggers(), 0, reason: 'opening the dialog must not trigger');

    await tester.tap(find.byKey(const Key('killswitchCancel')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('killswitchDialog')), findsNothing);
    expect(triggers(), 0, reason: 'cancel must not trigger');

    await tester.tap(find.byKey(const Key('emergencyStopButton')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('killswitchConfirm')));
    await tester.pumpAndSettle();
    expect(triggers(), 1);
    expect(find.text('Emergency stop engaged.'), findsOneWidget);
  });

  testWidgets('pending approval is read-only: no approve/deny control',
      (tester) async {
    final h = await _pumpApp(tester, signedIn: true);
    await tester.tap(find.text('Tasks'));
    await tester.pumpAndSettle();

    expect(find.text('Waiting for approval'), findsOneWidget);
    expect(find.byKey(const Key('waiting-9')), findsOneWidget);
    expect(find.text(ApprovalNotice.text), findsWidgets);

    // Nothing tappable anywhere is labelled approve/deny/reject/allow.
    final bad = RegExp(r'^(approve|deny|reject|allow)\b', caseSensitive: false);
    bool labelled(Finder button) => find
        .descendant(of: button, matching: find.byType(Text))
        .evaluate()
        .map((e) => (e.widget as Text).data ?? '')
        .any(bad.hasMatch);
    for (final type in [
      ButtonStyleButton,
      IconButton,
      FloatingActionButton,
      PopupMenuItem,
      Checkbox,
      Switch,
    ]) {
      for (final e in find.byType(type).evaluate()) {
        expect(labelled(find.byWidget(e.widget)), isFalse,
            reason: '$type with approval label');
      }
    }

    // Opening the waiting task shows the notice, still no control.
    await tester.tap(find.byKey(const Key('waiting-9')));
    await tester.pumpAndSettle();
    expect(find.text('Task #9'), findsOneWidget);
    expect(find.text(ApprovalNotice.text), findsOneWidget);
    expect(find.byType(ButtonStyleButton), findsNothing);
    expect(find.text('2. send_email'), findsOneWidget);

    // And no request ever touched an approval endpoint.
    for (final r in h.server.requests) {
      expect(r.url.path.toLowerCase(), isNot(contains('approv')));
    }
  });

  testWidgets('send command posts text', (tester) async {
    tester.view.physicalSize = const Size(800, 1400);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final h = await _pumpApp(tester, signedIn: true);
    await tester.enterText(find.byKey(const Key('commandField')), 'lock the screen');
    await tester.tap(find.byKey(const Key('sendCommandButton')));
    await tester.pumpAndSettle();
    final r = h.server.where('POST', '/api/command').single;
    expect(jsonDecode(r.body), {'text': 'lock the screen'});
    expect(find.text('Command sent to JARVIS.'), findsOneWidget);
  });

  testWidgets('activity tab lists history feed newest first', (tester) async {
    await _pumpApp(tester, signedIn: true);
    await tester.tap(find.text('Activity'));
    await tester.pumpAndSettle();
    final good = tester.getTopLeft(find.text('Good evening.'));
    final sys = tester.getTopLeft(find.text('Remote connection established.'));
    expect(good.dy, lessThan(sys.dy));
  });

  testWidgets('logout calls /api/logout and returns to login', (tester) async {
    final h = await _pumpApp(tester, signedIn: true);
    await tester.tap(find.byKey(const Key('accountMenu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('logoutItem')));
    await tester.pumpAndSettle();
    expect(h.server.where('POST', '/api/logout'), hasLength(1));
    expect(find.byKey(const Key('loginButton')), findsOneWidget);
    expect(await h.store.read(), isNull);
    expect(await h.store.lastServerUrl(), _url);
  });

  testWidgets('revoke all devices confirms, posts, returns to login',
      (tester) async {
    final h = await _pumpApp(tester, signedIn: true);
    await tester.tap(find.byKey(const Key('accountMenu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('revokeItem')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('revokeDialog')), findsOneWidget);
    expect(h.server.where('POST', '/api/revoke-devices'), isEmpty);
    await tester.tap(find.byKey(const Key('revokeConfirm')));
    await tester.pumpAndSettle();
    expect(h.server.where('POST', '/api/revoke-devices'), hasLength(1));
    expect(find.byKey(const Key('loginButton')), findsOneWidget);
    expect(find.text('All devices and sessions were revoked.'), findsOneWidget);
  });
}
