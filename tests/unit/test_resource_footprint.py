"""Phase 3 / P3-06 - resource guards for the 8 GB target."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def test_no_nvidia_probe_on_macos():
    src = (ROOT / "ui.py").read_text(encoding="utf-8")
    assert 'if self._pynvml_ok is None and _OS == "Darwin":' in src


def test_core_import_starts_no_background_threads():
    code = ("import sys,threading; sys.path.insert(0,'.');"
            "import core.policy, core.confirm, core.worker, core.goal_runner, core.scheduler,"
            " core.notify, core.taint, core.killswitch;"
            "print(len([t for t in threading.enumerate() if t.name != 'MainThread']))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip().splitlines()[-1] == "0"


def test_core_plus_tools_stay_under_budget():
    code = ("import sys,os,psutil; sys.path.insert(0,'.'); os.environ['QT_QPA_PLATFORM']='offscreen';"
            "from pathlib import Path; from core import action_loader;"
            "action_loader.discover_actions(Path('actions'), logger=lambda m: None);"
            "print(psutil.Process().memory_info().rss // 1048576)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=180)
    assert out.returncode == 0, out.stderr[-500:]
    rss = int(out.stdout.strip().splitlines()[-1])
    assert rss < 300, f"core + 62 tools use {rss} MB RSS (budget 300 MB)"
