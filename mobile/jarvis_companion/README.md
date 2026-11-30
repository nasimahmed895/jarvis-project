# JARVIS Companion (Android) — P5-04 foundation

Flutter client for the JARVIS dashboard server (`dashboard/server.py`). It
talks only to endpoints that already exist; it adds no server endpoint.

## What works (verified by `flutter test` against a mocked HTTP server)

| Feature | Endpoint(s) |
|---|---|
| Sign in with server address + one-time access key | `POST /login` `{"pin": KEY}` → `{"ok":true,"token":...}` / 401 `{"ok":false,"error":"Invalid or expired key"}` |
| Session kept across restarts (token in Android Keystore via `flutter_secure_storage`) | — |
| Status: server, TLS flag, clients, paired devices, queued commands | `GET /api/data/status` |
| Health metrics: uptime, CPU, RAM, disk | `GET /api/v1/metrics` |
| Emergency-stop state banner | `POST /api/killswitch` `{"action":"status"}` |
| Active goals/agents with progress bar and next step | `GET /api/v1/tasks/progress?limit=N` |
| Recent tasks (status, parent goal) | `GET /api/data/tasks?limit=N` |
| Task detail with steps (verb, tool, status, error; step `args` not shown) | `GET /api/v1/tasks/{id}` |
| Activity / notifications list (polled every 10 s, no push service) | `GET /api/data/history?limit=N` |
| Text command box | `POST /api/command` `{"text": "..."}` |
| Emergency stop (always behind a confirm dialog; trigger only) | `POST /api/killswitch` `{"action":"trigger"}` |
| Log out (also forgets the device pairing) | `POST /api/logout` `{"forget_device": true}` |
| Revoke all devices and sessions (confirm dialog) | `POST /api/revoke-devices` |

Any 401 (token expired after 12 h, revoked, or server restarted) clears the
stored token and goes back to the sign-in screen with a notice.

The access key is the one-time key shown by "Remote Control" in JARVIS on the
Mac. The server has no persistent password: `/login` only accepts these keys.
The QR `/auto-login` and `/api/device-login` flows are browser-only (the
device token is only handed out inside an HTML page), so the app does not use
them.

## Security boundary

- **No phone approval.** Approving actions from the phone is blocked by
  policy. The Mac HUD is the only approver. Tasks in `awaiting_user` are
  shown read-only with "Approve on the Mac HUD". The app has no
  approve/deny control and calls no approval endpoint. The test suite
  enforces this both at runtime (widget scan, request log) and statically
  (scan of `lib/` source).
- The only privileged calls are `/api/command` (it goes through JARVIS's own
  policy and approval gating on the Mac) and the killswitch *trigger*.
  Resetting the killswitch is HUD-only on the server.
- **TLS only.** Plain `http://` is refused before any I/O unless the host is
  `127.0.0.1`, `localhost`, `::1` or `10.0.2.2` (the Android emulator's alias
  for the host). Android's `network_security_config.xml` enforces the same
  rule at the OS level. URLs containing credentials, a path, a query or a
  fragment are rejected.
- The token is sent only in `Authorization: Bearer`. It never appears in a
  URL, and the client refuses to build a URL that contains it.
- Redirects are never followed, so a redirect cannot downgrade to http or
  forward the header. Every request has a 15 s timeout.
- `android:allowBackup="false"`, so the stored token is not included in
  cloud or adb backups.

## Run

```sh
cd mobile/jarvis_companion
flutter pub get
flutter analyze
flutter test
flutter build apk --debug          # -> build/app/outputs/flutter-apk/app-debug.apk
flutter run                        # with an emulator/device attached
```

Against a local server from the Android emulator, use
`http://10.0.2.2:8000`. Remote access needs the server running with TLS, at
`https://<mac-host>:8000`.

## Layout

- `lib/api/`: `server_url.dart` (URL policy), `jarvis_api.dart` (typed
  client, timeouts, no redirects), `errors.dart`, `models.dart`
- `lib/state/`: `session.dart` (auth state; 401 sends you back to login),
  `credential_store.dart` (secure and in-memory stores)
- `lib/screens/`: login, home (tabs), dashboard + command box, tasks, task
  detail, activity feed, emergency stop, read-only approval notice
- `test/`: `fake_server.dart` (MockClient stand-in for `server.py`),
  `api_test.dart`, `widget_test.dart`

## NOT verified

- Not run on a real phone or an emulator. Only `flutter test` (mocked HTTP)
  and a successful `flutter build apk --debug` have been done.
- Not tested against a real JARVIS server, over TLS or plain. Response shapes
  were taken from reading `dashboard/server.py`.
- TLS with a self-signed certificate: the app uses the platform trust store
  and has no certificate pinning, so a self-signed server certificate will be
  rejected unless it is installed on the device. This is not handled yet.
- `flutter_secure_storage` on a device: the storage path is exercised only
  through the in-memory store in tests.
- The WebSocket live feed is not used. Activity is polled instead.
- iOS is not set up (Android platform only).
