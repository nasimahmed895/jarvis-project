import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../api/errors.dart';
import '../api/jarvis_api.dart';
import '../api/server_url.dart';
import 'credential_store.dart';

enum SessionStatus { restoring, signedOut, signingIn, signedIn }

/// App-wide auth state. Owns the [JarvisApi] instance; screens call
/// [run] so that any 401 (expired / revoked token) drops the user back to
/// the login screen with a reason.
class SessionController extends ChangeNotifier {
  SessionController({
    required http.Client Function() clientFactory,
    required CredentialStore store,
    this.requestTimeout = const Duration(seconds: 15),
  })  : _clientFactory = clientFactory,
        _store = store;

  final http.Client Function() _clientFactory;
  final CredentialStore _store;
  final Duration requestTimeout;

  SessionStatus _status = SessionStatus.restoring;
  JarvisApi? _api;
  http.Client? _client;
  String? _message;
  String? _lastServerUrl;

  SessionStatus get status => _status;
  JarvisApi? get api => _api;
  String? get message => _message;
  String? get lastServerUrl => _lastServerUrl;

  /// Restore a stored session (no network call; the first request will
  /// bounce to login if the token has expired server-side).
  Future<void> restore() async {
    try {
      _lastServerUrl = await _store.lastServerUrl();
      final s = await _store.read();
      if (s != null) {
        _api = _newApi(parseServerUrl(s.serverUrl), s.token);
        _status = SessionStatus.signedIn;
      } else {
        _status = SessionStatus.signedOut;
      }
    } catch (_) {
      _status = SessionStatus.signedOut;
    }
    notifyListeners();
  }

  /// Validate the URL, POST /login and persist the token. Returns null on
  /// success or a user-facing error message.
  Future<String?> login(String serverUrl, String key) async {
    final Uri base;
    try {
      base = parseServerUrl(serverUrl);
    } on InsecureUrlException catch (e) {
      return e.message;
    }
    _status = SessionStatus.signingIn;
    _message = null;
    notifyListeners();
    final api = _newApi(base, null);
    try {
      final tok = await api.login(key);
      await _store.write(StoredSession(serverUrl: base.toString(), token: tok));
      _api = api;
      _lastServerUrl = base.toString();
      _status = SessionStatus.signedIn;
      notifyListeners();
      return null;
    } on ApiException catch (e) {
      _status = SessionStatus.signedOut;
      notifyListeners();
      return e.message;
    }
  }

  /// Run an authenticated call. 401 → sign out with "session expired".
  Future<T> run<T>(Future<T> Function(JarvisApi api) fn) async {
    final api = _api;
    if (api == null) throw const NotSignedInException();
    try {
      return await fn(api);
    } on UnauthorizedException {
      await _signOutLocal('Session expired or revoked. Sign in again.');
      rethrow;
    } on NotSignedInException {
      await _signOutLocal('Session expired or revoked. Sign in again.');
      rethrow;
    }
  }

  /// POST /api/logout, then clear local state regardless of the result.
  Future<void> logout({bool forgetDevice = true}) async {
    try {
      await _api?.logout(forgetDevice: forgetDevice);
    } on ApiException {
      // token already invalid / offline: local sign-out still happens.
    }
    await _signOutLocal(null);
  }

  /// POST /api/revoke-devices (signs out every device including this one).
  /// Returns null on success or an error message; local state is cleared
  /// either way only on success or 401.
  Future<String?> revokeAllDevices() async {
    final api = _api;
    if (api == null) return 'Not signed in';
    try {
      await api.revokeAllDevices();
      await _signOutLocal('All devices and sessions were revoked.');
      return null;
    } on UnauthorizedException {
      await _signOutLocal('Session expired or revoked. Sign in again.');
      return null;
    } on ApiException catch (e) {
      return e.message;
    }
  }

  Future<void> _signOutLocal(String? reason) async {
    _api = null;
    _client?.close();
    _client = null;
    try {
      await _store.clear();
    } catch (_) {}
    _message = reason;
    _status = SessionStatus.signedOut;
    notifyListeners();
  }

  JarvisApi _newApi(Uri base, String? token) {
    _client?.close();
    final c = _clientFactory();
    _client = c;
    return JarvisApi(
        client: c, baseUri: base, token: token, timeout: requestTimeout);
  }

  @override
  void dispose() {
    _client?.close();
    super.dispose();
  }
}
