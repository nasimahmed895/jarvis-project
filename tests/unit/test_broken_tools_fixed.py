"""Phase 2 / P2-03 - the known-broken tools, each pinned to its root cause.
No real network, browser, OS input or message is used."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


# ------------------------------------------------------------------ YouTube
def test_youtube_uses_the_1x_instance_api_and_snippet_objects(monkeypatch):
    from actions import youtube_video as yv

    class Transcript:
        def fetch(self):
            return [SimpleNamespace(text="hello"), SimpleNamespace(text="world")]

    class TList:
        def find_manually_created_transcript(self, langs):
            return Transcript()

    class Api:                                   # 1.x: no classmethod list_transcripts
        def list(self, vid):
            assert vid == "abc"
            return TList()
    monkeypatch.setattr(yv, "YouTubeTranscriptApi", Api)
    monkeypatch.setattr(yv, "_TRANSCRIPT_OK", True)
    assert yv._get_transcript("abc") == "hello world"


def test_youtube_still_supports_the_old_api(monkeypatch):
    from actions import youtube_video as yv

    class T:
        def fetch(self):
            return [{"text": "old"}, {"text": "api"}]

    class L:
        def find_manually_created_transcript(self, langs):
            return T()

    class Old:
        @staticmethod
        def list_transcripts(vid):
            return L()
    monkeypatch.setattr(yv, "YouTubeTranscriptApi", Old)
    monkeypatch.setattr(yv, "_TRANSCRIPT_OK", True)
    assert yv._get_transcript("x") == "old api"


def test_installed_library_matches_the_fix():
    yta = pytest.importorskip("youtube_transcript_api")
    api = yta.YouTubeTranscriptApi
    assert hasattr(api, "list_transcripts") or hasattr(api(), "list")


# ------------------------------------------------------------------ weather
def test_weather_returns_real_data_not_a_browser(monkeypatch):
    from actions import weather_report as w
    from core import grounded
    monkeypatch.setattr(grounded, "weather", lambda city=None: grounded.Claim(
        text="Dhaka: light rain · 27.0°C · humidity 80% · wind 9 km/h", tag="verified",
        confidence=0.85, sources=["open-meteo-forecast"]))
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("must not open a browser"))
    out = w.weather_action({"city": "Dhaka"})
    assert "27.0°C" in out and "Open-Meteo" in out
    assert "CURRENT conditions" in w.weather_action({"city": "Dhaka", "time": "tomorrow"})


def test_weather_failure_is_reported_as_failure(monkeypatch):
    from actions import weather_report as w
    from core import grounded
    monkeypatch.setattr(grounded, "weather", lambda city=None: grounded.Claim(
        text="weather for Atlantis unavailable — could not geocode", tag="unknown"))
    out = w.weather_action({"city": "Atlantis"})
    assert out.startswith("I could not get the weather") and "Showing" not in out


# ------------------------------------------------------------------ Retina
def test_retina_image_pixels_map_to_logical_points():
    from actions.computer_control import image_to_logical as f
    assert f(2000, 1000, 2880, 1800, 1440, 900) == (1000, 500)      # 2x Retina
    assert f(100, 50, 1440, 900, 1440, 900) == (100, 50)            # 1x display
    assert f(2879, 1799, 2880, 1800, 1440, 900) == (1440 - 1, 900 - 1)
    assert f(3000, 10, 2880, 1800, 1440, 900) is None               # outside the image
    assert f(1, 1, 0, 0, 1440, 900) is None


def test_screen_find_prompt_uses_image_size_and_scales(monkeypatch):
    src = open(__import__("actions.computer_control", fromlist=["x"]).__file__, encoding="utf-8").read()
    assert "This screenshot image is {iw}×{ih} pixels" in src
    assert "return image_to_logical(" in src


# ---------------------------------------------------------------- send_message
def test_blind_desktop_send_never_claims_sent(monkeypatch):
    from actions import send_message as sm
    monkeypatch.setattr(sm, "_open_app", lambda a: True)
    monkeypatch.setattr(sm, "_search_in_app", lambda q: None)
    monkeypatch.setattr(sm, "_paste_text", lambda t: None)
    monkeypatch.setattr(sm.time, "sleep", lambda s: None)
    monkeypatch.setattr(sm, "pyautogui", SimpleNamespace(press=lambda k: None), raising=False)
    out = sm._desktop_send("Telegram", "Ann", "hi")
    assert "could NOT be verified" in out and not out.startswith("Message sent")


def test_send_now_does_not_tick_an_unverified_send(monkeypatch, capsys):
    from actions import send_message as sm
    monkeypatch.setattr(sm, "_resolve_platform", lambda p: lambda r, m: (
        f"Typed a message to {r} in X, but delivery could NOT be verified"))
    sm._send_now("x", "Ann", "hi")
    assert "❌" in capsys.readouterr().out


def test_imessage_passes_recipient_and_text_as_argv_data(monkeypatch):
    from actions import send_message as sm
    import subprocess
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(sm, "_get_os", lambda: "mac")
    monkeypatch.setattr(subprocess, "run", fake_run)
    evil = 'hi" & do shell script "rm -rf ~" & "'
    out = sm._send_imessage("+15550001", evil)
    assert out.startswith("Message to +15550001 accepted by Messages")
    assert seen["argv"][-2:] == ["+15550001", evil]
    assert all(evil not in a for a in seen["argv"][:-2])               # never script source


def test_imessage_failure_is_not_sent(monkeypatch):
    from actions import send_message as sm
    import subprocess
    monkeypatch.setattr(sm, "_get_os", lambda: "mac")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="execution error: buddy not found"))
    assert "was NOT sent" in sm._send_imessage("nobody", "hi")
