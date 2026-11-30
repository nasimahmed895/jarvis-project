"""
Secret redaction for anything that leaves the provider layer.

Error messages from HTTP bodies, SDK exceptions and request URLs can carry an
API key (Gemini puts it in a `?key=` query string; OpenAI echoes a truncated
key in 401 bodies). Every message that becomes a ProviderError, a log line or
a report passes through `redact` first, so a key cannot leak by accident.
"""
from __future__ import annotations

import os
import re

KEY_ENV_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY")

_PLACEHOLDER = "[REDACTED]"

# Shape-based patterns: catch keys even when they are not in the environment
# (a key pasted into a request body, a key from a different account).
_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{6,}"),                 # OpenAI / Anthropic
    re.compile(r"AIza[0-9A-Za-z_\-]{10,}"),               # Google API keys
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{6,}"),    # Authorization header
    re.compile(r"(?i)((?:api[_-]?key|x-api-key|x-goog-api-key|key)"
               r"[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._\-]{6,}"),
)


def _env_secrets() -> list[str]:
    out = []
    for name in KEY_ENV_VARS:
        val = os.environ.get(name, "")
        if len(val) >= 6:
            out.append(val)
    return out


def redact(text: object, extra_secrets: tuple[str, ...] = ()) -> str:
    """Return `text` as a string with every known or key-shaped secret removed."""
    s = str(text)
    # Longest first so a key that contains another is replaced whole.
    for secret in sorted([*_env_secrets(), *extra_secrets], key=len, reverse=True):
        if len(secret) >= 6:
            s = s.replace(secret, _PLACEHOLDER)
    for pat in _PATTERNS:
        if pat.groups:
            s = pat.sub(lambda m: m.group(1) + _PLACEHOLDER, s)
        else:
            s = pat.sub(_PLACEHOLDER, s)
    return s
