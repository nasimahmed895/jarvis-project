"""Phase 5 / P5-05: offline voice fallback. No audio is played and no engine
or model is required: subprocess calls are replaced by fakes."""
from __future__ import annotations

import json
import types
from pathlib import Path

from core import offline_voice as ov

ROOT = Path(__file__).resolve().parent.parent.parent


class Run:
    def __init__(self, rc=0, out=b""):
        self.calls, self.rc, self.out = [], rc, out

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        return types.SimpleNamespace(returncode=self.rc, stdout=self.out, stderr=b"")


def test_speak_passes_text_on_stdin_never_as_an_option(monkeypatch):
    monkeypatch.setattr(ov, "tts_engine", lambda: "/usr/bin/say")
    r = Run()
    assert ov.speak("-o /etc/passwd hello", runner=r)
    args, kw = r.calls[0]
    assert args == ["/usr/bin/say", "-f", "-"] and kw["input"] == b"-o /etc/passwd hello"
    assert kw["timeout"] == ov.TTS_TIMEOUT_S


def test_speak_without_engine_or_text_is_a_quiet_no(monkeypatch):
    monkeypatch.setattr(ov, "tts_engine", lambda: None)
    assert ov.speak("hi") is False
    monkeypatch.setattr(ov, "tts_engine", lambda: "/usr/bin/say")
    assert ov.speak("   ") is False


def test_stt_needs_binary_and_a_real_model_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ov.shutil, "which", lambda n: "/opt/bin/whisper-cli" if n == "whisper-cli" else None)
    assert ov.stt_engine(tmp_path) is None                            # no model: no STT
    (tmp_path / "ggml-tiny.en.bin").write_bytes(b"x" * 10)            # truncated download
    assert ov.stt_engine(tmp_path) is None
    (tmp_path / "ggml-base.en.bin").write_bytes(b"x" * 2_000_000)
    assert ov.stt_engine(tmp_path)[1].name == "ggml-base.en.bin"
    link = tmp_path / "ggml-tiny.en.bin"
    link.unlink()
    link.symlink_to(tmp_path / "ggml-base.en.bin")                    # symlinks are not trusted
    assert ov.stt_engine(tmp_path)[1].name == "ggml-base.en.bin"


def test_transcribe_runs_a_bounded_child_process(tmp_path, monkeypatch):
    monkeypatch.setattr(ov.shutil, "which", lambda n: "/opt/bin/whisper-cli" if n == "whisper-cli" else None)
    (tmp_path / "ggml-tiny.en.bin").write_bytes(b"x" * 2_000_000)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    r = Run(out=b"  Emergency   stop.\n")
    assert ov.transcribe(wav, models_dir=tmp_path, runner=r) == "Emergency stop."
    args, kw = r.calls[0]
    assert args[0] == "/opt/bin/whisper-cli" and kw["timeout"] == ov.STT_TIMEOUT_S
    assert ov.transcribe(wav, models_dir=tmp_path, runner=Run(rc=1)) is None


def test_availability_never_downloads_and_explains(tmp_path, monkeypatch):
    monkeypatch.setattr(ov.shutil, "which", lambda n: None)
    a = ov.availability(tmp_path)
    assert a["stt"] is False and "owner decision" in a["stt_hint"]


def test_local_intents_are_fixed_and_stop_works_offline():
    stopped = []
    assert "Emergency stop engaged" in ov.handle_local("JARVIS, emergency stop now",
                                                       engage_stop=stopped.append)
    assert stopped == ["offline voice"]
    assert ov.handle_local("what time is it").startswith("It is ")
    out = ov.handle_local("send an email to the bank and transfer money")
    assert "offline" in out and stopped == ["offline voice"]          # nothing else runs


def test_fallback_announces_once_per_outage_and_recovers(tmp_path):
    said, logs = [], []
    fb = ov.OfflineFallback(announce=said.append, log=logs.append,
                            settings_path=tmp_path / "missing.json")       # default mode: tts
    assert [fb.failure() for _ in range(ov.FAILS_TO_OFFLINE - 1)] == [False] * (ov.FAILS_TO_OFFLINE - 1)
    assert fb.failure() is True and fb.offline
    assert fb.failure() is False and len(said) == 1                       # once per outage
    assert fb.failure(network=False) is False
    assert fb.success() is True and not fb.offline and logs[-1] == "SYS: Cloud voice is back."
    assert fb.success() is False


def test_mode_off_stays_silent(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({"mode": "off"}))
    said = []
    fb = ov.OfflineFallback(announce=said.append, log=lambda m: None, settings_path=p)
    for _ in range(5):
        fb.failure()
    assert fb.offline and said == []
    p.write_text("not json")
    assert ov.settings(p)["mode"] == "tts"                                # bad file: safe default


def test_network_error_heuristic():
    assert ov.is_network_error(ConnectionRefusedError())
    assert ov.is_network_error(TimeoutError())
    assert ov.is_network_error(Exception("[Errno 8] nodename nor servname provided"))
    assert not ov.is_network_error(Exception("API key not valid"))
    assert not ov.is_network_error(PermissionError())


def test_offline_voice_is_not_loaded_at_startup_and_main_wires_both_edges():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    top = src[:src.index("class ")]
    assert "offline_voice" not in top                                   # lazy: no import at startup
    assert "self._offline_voice().success()" in src
    assert "self._offline_voice().failure(network=True)" in src
