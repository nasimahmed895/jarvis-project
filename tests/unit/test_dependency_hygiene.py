"""Phase 2 / P2-06 - dependency hygiene."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
REMOVED = ["google-api-python-client", "google-auth-oauthlib", "tinytuya", "paho-mqtt",
           "openpyxl", "beautifulsoup4"]


def _reqs():
    out = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line)
    return out


def test_unused_packages_are_gone():
    names = {re.split(r"[<>=\[;\s]", r, maxsplit=1)[0].lower() for r in _reqs()}
    assert not names & set(REMOVED)


def test_every_cross_platform_requirement_is_version_bounded():
    unbounded = [r for r in _reqs()
                 if ";" not in r and not re.search(r"[<>=]", r) and not r.startswith("yt-dlp")]
    # yt-dlp is deliberately unpinned: YouTube changes weekly (documented in the file).
    assert unbounded == [], unbounded


def test_dev_agent_never_installs_into_jarvis_interpreter():
    src = (ROOT / "actions" / "dev_agent.py").read_text(encoding="utf-8")
    assert '[sys.executable, "-m", "pip"' not in src
    assert "parts[0] = sys.executable" not in src
    assert "_project_python(project_dir)" in src


def test_project_python_creates_an_isolated_venv(tmp_path, monkeypatch):
    from actions import dev_agent
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        (tmp_path / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".venv" / "bin" / "python").write_text("")
        return None
    monkeypatch.setattr(dev_agent.subprocess, "run", fake_run)
    py = dev_agent._project_python(tmp_path)
    assert py.endswith(".venv/bin/python") and calls[0][1:3] == ["-m", "venv"]
    dev_agent._project_python(tmp_path)
    assert len(calls) == 1                                   # reused, not recreated
