import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Persisted session: server base URL + bearer token. The access key used
/// to sign in is never stored.
class StoredSession {
  const StoredSession({required this.serverUrl, required this.token});
  final String serverUrl;
  final String token;
}

abstract class CredentialStore {
  Future<StoredSession?> read();
  Future<void> write(StoredSession session);
  Future<void> clear();

  /// Last server URL (kept after logout so the user need not retype it).
  Future<String?> lastServerUrl();
}

/// Android Keystore-backed storage via flutter_secure_storage.
class SecureCredentialStore implements CredentialStore {
  SecureCredentialStore([FlutterSecureStorage? storage])
      : _s = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _s;
  static const _kUrl = 'jarvis.server_url';
  static const _kToken = 'jarvis.token';

  @override
  Future<StoredSession?> read() async {
    final url = await _s.read(key: _kUrl);
    final tok = await _s.read(key: _kToken);
    if (url == null || tok == null || tok.isEmpty) return null;
    return StoredSession(serverUrl: url, token: tok);
  }

  @override
  Future<void> write(StoredSession session) async {
    await _s.write(key: _kUrl, value: session.serverUrl);
    await _s.write(key: _kToken, value: session.token);
  }

  @override
  Future<void> clear() => _s.delete(key: _kToken);

  @override
  Future<String?> lastServerUrl() => _s.read(key: _kUrl);
}

/// In-memory store (tests, or a platform without secure storage).
class MemoryCredentialStore implements CredentialStore {
  StoredSession? _session;
  String? _url;

  @override
  Future<StoredSession?> read() async => _session;

  @override
  Future<void> write(StoredSession session) async {
    _session = session;
    _url = session.serverUrl;
  }

  @override
  Future<void> clear() async => _session = null;

  @override
  Future<String?> lastServerUrl() async => _url;
}
