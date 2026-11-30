/// Typed errors raised by [JarvisApi]. Screens catch [ApiException] and show
/// [ApiException.message]; [UnauthorizedException] additionally signs out.
sealed class ApiException implements Exception {
  const ApiException(this.message);
  final String message;

  @override
  String toString() => '$runtimeType: $message';
}

/// The server URL is not allowed (plain http to a non-local host, bad
/// scheme, credentials/query in the URL, ...). Raised before any I/O.
class InsecureUrlException extends ApiException {
  const InsecureUrlException(super.message);
}

/// 401 from the server: token missing, expired or revoked, or bad login key.
class UnauthorizedException extends ApiException {
  const UnauthorizedException([super.message = 'Unauthorized']);
}

/// 403 from the server (e.g. killswitch reset is HUD-only).
class ForbiddenException extends ApiException {
  const ForbiddenException([super.message = 'Forbidden']);
}

/// 429 from the server's per-IP rate limiter.
class RateLimitedException extends ApiException {
  const RateLimitedException([super.message = 'Rate limit exceeded']);
}

/// Any other non-2xx status, or a 3xx (redirects are never followed).
class HttpStatusException extends ApiException {
  const HttpStatusException(this.statusCode, String message) : super(message);
  final int statusCode;
}

/// The request did not complete within the client timeout.
class ApiTimeoutException extends ApiException {
  const ApiTimeoutException([super.message = 'Request timed out']);
}

/// Socket / TLS / DNS failure, or an unparseable response body.
class NetworkException extends ApiException {
  const NetworkException(super.message);
}

/// A call that needs a session was made without one.
class NotSignedInException extends ApiException {
  const NotSignedInException([super.message = 'Not signed in']);
}
