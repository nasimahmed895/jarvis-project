"""Guard: files that were CRLF in the Phase 0 baseline (9060f2b) stay CRLF.

Text-mode rewrites silently converted CRLF files to LF, turning small edits
into whole-file diffs (found at the Phase 1 boundary: actions/file_controller.py,
core/gemini.py, core/action_loader.py)."""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]

CRLF_FILES = ['actions/browser_control.py',
              'actions/code_helper.py',
              'actions/computer_control.py',
              'actions/computer_settings.py',
              'actions/desktop.py',
              'actions/dev_agent.py',
              'actions/file_controller.py',
              'actions/file_processor.py',
              'actions/flight_finder.py',
              'actions/game_updater.py',
              'actions/open_app.py',
              'actions/proactive.py',
              'actions/reminder.py',
              'actions/send_message.py',
              'actions/video_player.py',
              'actions/weather_report.py',
              'actions/web_search.py',
              'actions/youtube_video.py',
              'core/action_loader.py',
              'core/audio_devices.py',
              'core/avatar.py',
              'core/avatar_mesh.py',
              'core/echo.py',
              'core/gemini.py',
              'experimental/installer.py',
              'core/plugin_loader.py',
              'core/viseme.py',
              'core/wake_word.py',
              'dashboard/server.py',
              'main.py',
              'memory/config_manager.py',
              'memory/memory_manager.py',
              'setup.py']


@pytest.mark.parametrize("rel", CRLF_FILES)
def test_crlf_files_stay_crlf(rel):
    data = (ROOT / rel).read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n") > 0, rel
