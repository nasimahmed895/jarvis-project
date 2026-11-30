"""
core/offline_voice.py - offline voice fallback (Phase 5 / P5-05).

Cloud voice (Gemini Live) and offline voice are separate paths. Nothing here
is imported by the Live pipeline at startup, nothing loads a model into the
JARVIS process, and nothing is downloaded: every engine runs as a short-lived
child process, so the app's own memory does not grow.

  TTS  macOS `say` (built in, no download). Text goes through stdin, never
       through argv, so text starting with '-' cannot become an option.
  STT  whisper.cpp CLI (`whisper-cli`, e.g. `brew install whisper-cpp`) plus a
       ggml model file the OWNER downloads into memory/models/. Detected only;
       JARVIS never fetches a model itself.

Fallback (OfflineFallback): after FAILS_TO_OFFLINE consecutive network
failures of the Live session JARVIS enters offline mode, says so once
(if TTS is enabled), and leaves it on the first successful connection.

NOT YET WIRED (review M2): transcribe() and handle_local() - the offline
recognizer and its fixed intents (emergency stop, time, status) - are
implemented and tested but no offline microphone listener calls them yet.
Until one is wired and validated on the Mac, the spoken notice does not
promise a voice emergency stop.

Settings (memory/voice_offline.json, owner-editable):
    {"mode": "off" | "tts" | "full"}     default "tts"
      off   no offline voice at all (HUD log only)
      tts   speak the outage notice                 (no download needed)
      full  tts + local speech recognition          (needs whisper.cpp + model)
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = _ROOT / "memory" / "voice_offline.json"
MODELS_DIR = _ROOT / "memory" / "models"
MODES = ("off", "tts", "full")
FAILS_TO_OFFLINE = 3
TTS_TIMEOUT_S = 30
STT_TIMEOUT_S = 60
# Smallest first: what we look for in MODELS_DIR (sizes per the whisper.cpp README).
MODEL_CANDIDATES = ("ggml-tiny.en.bin", "ggml-base.en.bin", "ggml-small.en.bin")
_WHISPER_BINS = ("whisper-cli", "whisper-cpp", "main")


def settings(path: Optional[Path] = None) -> dict:
    try:
        data = json.loads((path or SETTINGS_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    mode = data.get("mode") if data.get("mode") in MODES else "tts"
    return {"mode": mode}


# ------------------------------------------------------------- engines
def tts_engine() -> Optional[str]:
    return shutil.which("say")


def stt_engine(models_dir: Optional[Path] = None) -> Optional[tuple[str, Path]]:
    """(binary, model) when whisper.cpp and a model are both present."""
    binary = next((b for b in (shutil.which(n) for n in _WHISPER_BINS[:2]) if b), None)
    if not binary:
        return None
    d = models_dir or MODELS_DIR
    for name in MODEL_CANDIDATES:
        p = d / name
        if p.is_file() and not p.is_symlink() and p.stat().st_size > 1_000_000:
            return binary, p
    return None


def availability(models_dir: Optional[Path] = None) -> dict:
    stt = stt_engine(models_dir)
    return {"tts": bool(tts_engine()), "tts_engine": "macOS say" if tts_engine() else None,
            "stt": bool(stt), "stt_engine": f"whisper.cpp ({stt[1].name})" if stt else None,
            "stt_hint": None if stt else
            "install whisper.cpp (brew install whisper-cpp) and put a ggml model "
            f"({', '.join(MODEL_CANDIDATES)}) in {MODELS_DIR} - owner decision (disk)"}


# ------------------------------------------------------------- actions
def speak(text: str, *, out_file: Optional[Path] = None,
          runner: Callable = subprocess.run) -> bool:
    """Say `text` (or render it to `out_file`, AIFF/WAV by extension).
    Returns True on success. Never raises."""
    exe = tts_engine()
    text = (text or "").strip()[:2000]
    if not exe or not text:
        return False
    args = [exe, "-f", "-"]
    if out_file is not None:
        args += ["-o", str(out_file)]
        if str(out_file).endswith(".wav"):
            args += ["--file-format=WAVE", "--data-format=LEI16@16000"]
    try:
        r = runner(args, input=text.encode("utf-8"), capture_output=True, timeout=TTS_TIMEOUT_S)
        return r.returncode == 0
    except Exception:
        return False


def transcribe(wav: Path, *, models_dir: Optional[Path] = None,
               runner: Callable = subprocess.run) -> Optional[str]:
    """16 kHz mono WAV -> text with whisper.cpp, or None when unavailable or
    failed. Runs as a child process with a timeout; nothing stays loaded."""
    eng = stt_engine(models_dir)
    wav = Path(wav)
    if not eng or not wav.is_file():
        return None
    binary, model = eng
    try:
        r = runner([binary, "-m", str(model), "-f", str(wav), "-nt", "-np", "-l", "en",
                    "-t", "4"], capture_output=True, timeout=STT_TIMEOUT_S)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else str(r.stdout)
    return " ".join(out.split()) or None


# ------------------------------------------------------------- local intents
@dataclass(frozen=True)
class Intent:
    name: str
    pattern: re.Pattern


LOCAL_INTENTS = (
    Intent("emergency_stop", re.compile(r"\b(emergency stop|stop everything|abort all|kill switch)\b")),
    Intent("time", re.compile(r"\bwhat(?:'s| is) the time\b|\bwhat time is it\b")),
    Intent("status", re.compile(r"\b(status|are you (?:there|online))\b")),
)


def match_intent(text: str) -> Optional[str]:
    t = (text or "").lower()
    for it in LOCAL_INTENTS:
        if it.pattern.search(t):
            return it.name
    return None


def handle_local(text: str, *, engage_stop: Optional[Callable[[str], None]] = None) -> str:
    """Answer a transcribed utterance while offline. Only fixed intents run;
    nothing here reaches a tool or the planner, and nothing needs approval
    except the emergency stop, which only ever makes JARVIS do LESS."""
    intent = match_intent(text)
    if intent == "emergency_stop":
        if engage_stop is None:
            from core import killswitch
            killswitch.trigger("offline voice")
        else:
            engage_stop("offline voice")
        return "Emergency stop engaged. All automated work is paused."
    if intent == "time":
        return time.strftime("It is %H:%M.")
    if intent == "status":
        return "I'm offline. The cloud voice will come back on its own when the connection does."
    return "I'm offline, so I can only do an emergency stop or tell the time right now."


# ------------------------------------------------------------- fallback state
class OfflineFallback:
    """Tracks Live connectivity. `failure()` after each failed connection
    attempt, `success()` once a session is up. Announces each outage once."""

    def __init__(self, *, announce: Optional[Callable[[str], object]] = None,
                 log: Callable[[str], object] = print, settings_path: Optional[Path] = None):
        self._fails = 0
        self.offline = False
        self._lock = threading.Lock()
        self._announce = announce
        self._log = log
        self._settings_path = settings_path

    def _mode(self) -> str:
        return settings(self._settings_path)["mode"]

    def failure(self, network: bool = True) -> bool:
        """Returns True when this call switched JARVIS into offline mode."""
        if not network:
            return False
        with self._lock:
            self._fails += 1
            if self.offline or self._fails < FAILS_TO_OFFLINE:
                return False
            self.offline = True
        mode = self._mode()
        self._log("SYS: Cloud voice unreachable - offline mode "
                  f"({'speech notice only' if mode == 'tts' else mode}).")
        if mode in ("tts", "full"):
            # review M2: no offline microphone listener is wired yet, so the
            # notice must not promise a spoken emergency stop. Use the HUD
            # STOP ALL button or Ctrl+Shift+K.
            msg = ("I've lost my connection. I'll keep trying in the background. "
                   "The stop button on screen still works.")
            say = self._announce or (lambda m: threading.Thread(
                target=speak, args=(m,), daemon=True).start())
            try:
                say(msg)
            except Exception:
                pass
        return True

    def success(self) -> bool:
        """Returns True when this call ended an offline period."""
        with self._lock:
            was = self.offline
            self._fails, self.offline = 0, False
        if was:
            self._log("SYS: Cloud voice is back.")
        return was


_NET_MARKERS = ("getaddrinfo", "nodename nor servname", "network is unreachable",
                "connection refused", "connection reset", "timed out", "temporary failure",
                "name or service not known", "no route to host", "ssl", "eof occurred")


def is_network_error(exc: BaseException) -> bool:
    """Heuristic: DNS / socket / TLS / timeout failures, not auth or quota."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)) and not isinstance(
            exc, (PermissionError, FileNotFoundError)):
        return True
    s = str(exc).lower()
    return any(m in s for m in _NET_MARKERS)
