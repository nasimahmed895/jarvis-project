"""Phase 3 / P3-05: the macOS CI workflow exists and runs what the docs claim."""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def test_macos_workflow_runs_lint_selftest_and_suite():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "macos.yml").read_text())
    job = wf["jobs"]["test"]
    assert job["runs-on"].startswith("macos")
    assert "3.14" in job["strategy"]["matrix"]["python-version"]
    runs = " ".join(str(s.get("run", "")) for s in job["steps"])
    assert "selftest.py" in runs and "pytest" in runs and "ruff check" in runs and "pip check" in runs
