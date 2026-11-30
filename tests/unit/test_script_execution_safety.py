"""Phase 2 / P2-05 - model text never becomes executable code unchecked."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
SOURCES = sorted([*ROOT.glob("actions/*.py"), *ROOT.glob("core/**/*.py"),
                  *ROOT.glob("plugins/*.py"), ROOT / "main.py", ROOT / "ui.py",
                  *ROOT.glob("dashboard/*.py")])
# The single reviewed dynamic-execution site (validated + HUD-approved).
EXEC_ALLOWED = {("actions/desktop.py", "_exec_generated")}
# Reviewed shell=True sites whose command is built from INTERNAL values only
# (never model text): the Windows firewall .bat JARVIS writes itself, run
# only after the owner opted into remote dashboard access.
SHELL_ALLOWED = {("dashboard/server.py", "_ensure_network_access")}


def _funcs(tree):
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(n):
                out[id(sub)] = n.name
    return out


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_shell_true_with_a_non_constant_command(path):
    rel = str(path.relative_to(ROOT))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    owner = _funcs(tree)
    for n in ast.walk(tree):
        if (rel, owner.get(id(n))) in SHELL_ALLOWED:
            continue
        if isinstance(n, ast.Call) and any(
                k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in n.keywords):
            first = n.args[0] if n.args else None
            assert isinstance(first, ast.Constant) and isinstance(first.value, str), \
                f"{path.relative_to(ROOT)}:{n.lineno} shell=True with a built command"


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_exec_and_eval_only_at_the_reviewed_site(path):
    rel = str(path.relative_to(ROOT))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    owner = _funcs(tree)
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("exec", "eval"):
            assert (rel, owner.get(id(n))) in EXEC_ALLOWED, f"{rel}:{n.lineno} {n.func.id}()"


# ------------------------------------------------------- desktop validator
from actions.desktop import validate_generated_code as V  # noqa: E402


@pytest.mark.parametrize("code", [
    "import os\nos.system('x')",
    "().__class__.__bases__[0].__subclasses__()",
    "x = __builtins__",
    "eval('1')", "exec('1')", "open('/etc/passwd').read()", "getattr(pyautogui, 'x')",
    "Path('~/x').unlink()", "shutil.rmtree('/')", "Path('a').write_text('k')",
    "class X: pass", "x = 1\n" * 400,
])
def test_validator_rejects(code):
    assert V(code) is not None


@pytest.mark.parametrize("code", [
    "pyautogui.hotkey('command', 'space')\ntime.sleep(0.5)\npyautogui.write('Notes')",
    "for p in Path(os_path.expanduser('~/Desktop')).iterdir():\n    print(p.name)",
])
def test_validator_allows_plain_automation(code):
    assert V(code) is None


def test_exec_path_revalidates_before_running():
    from actions import desktop
    out = desktop._exec_generated("().__class__.__subclasses__()")
    from core import refusal
    assert refusal.is_refusal(out)


def test_open_app_never_shells_out_with_model_text():
    src = (ROOT / "actions" / "open_app.py").read_text(encoding="utf-8")
    assert 'f"start {app_name}", shell=True' not in src and "os.startfile(app_name)" in src
