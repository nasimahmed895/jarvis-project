import 'errors.dart';

/// Hosts allowed over plain http: loopback, and the Android emulator's alias
/// for the host machine's loopback. Everything else must be https because
/// the JARVIS dashboard only listens remotely over TLS.
const Set<String> kCleartextAllowedHosts = {
  '127.0.0.1',
  'localhost',
  '10.0.2.2',
  '::1',
};

/// Parse and validate a user-entered server address.
///
/// Returns a base [Uri] containing only scheme, host, port and no path,
/// query, fragment or userinfo. Throws [InsecureUrlException] otherwise.
/// A bare host ("mac.local:8000") is treated as https.
Uri parseServerUrl(String input) {
  var raw = input.trim();
  if (raw.isEmpty) {
    throw const InsecureUrlException('Enter the JARVIS server address');
  }
  if (!raw.contains('://')) {
    raw = 'https://$raw';
  }
  final Uri uri;
  try {
    uri = Uri.parse(raw);
  } on FormatException {
    throw const InsecureUrlException('Server address is not a valid URL');
  }
  final scheme = uri.scheme.toLowerCase();
  final host = uri.host.toLowerCase();
  if (host.isEmpty) {
    throw const InsecureUrlException('Server address has no host');
  }
  if (uri.userInfo.isNotEmpty) {
    throw const InsecureUrlException(
        'Credentials must not be part of the server address');
  }
  if (uri.hasQuery || uri.hasFragment) {
    throw const InsecureUrlException(
        'Server address must not contain a query or fragment');
  }
  if (uri.path.isNotEmpty && uri.path != '/') {
    throw const InsecureUrlException(
        'Server address must not contain a path');
  }
  if (scheme == 'https') {
    // ok
  } else if (scheme == 'http') {
    if (!kCleartextAllowedHosts.contains(host)) {
      throw const InsecureUrlException(
          'Plain http is only allowed for 127.0.0.1, localhost or 10.0.2.2 '
          '(emulator). Use https:// for remote access.');
    }
  } else {
    throw InsecureUrlException('Unsupported scheme "$scheme"');
  }
  return Uri(
    scheme: scheme,
    host: uri.host,
    port: uri.hasPort ? uri.port : null,
  );
}
