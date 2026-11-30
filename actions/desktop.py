#desktop.py
import os
import sys
import json
import shutil
import subprocess
import tempfile
import platform
from pathlib import Path
from datetime import datetime
from core.refusal import refused as _refused

try:
    import pyautogui
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

def _get_api_key() -> str:
    """Gemini key via the single resolver (env -> keychain -> config);
    Phase 3 review L6 - file-only readers broke keychain installs."""
    from core.secrets import resolve_gemini_key
    key = resolve_gemini_key()
    if not key:
        raise RuntimeError("No Gemini API key is configured.")
    return key
    
def _get_desktop() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_DESKTOP_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Desktop"

def _build_sandbox() -> dict:
    """Function-only facades (Phase 2 review C1). The previous sandbox handed
    the generated code real module objects (pyautogui, Path, shutil, time,
    os_path), and `pyautogui.os` / `pyautogui.sys.modules` / `Path.open` /
    `getattr` aliases reached the whole interpreter. Here every name is a
    plain function or a constant: functions expose only dunder attributes,
    which the AST validator rejects, so there is nothing to walk."""
    import time as _time

    def _pg(name):
        def call(*a, **k):
            if not _PYAUTOGUI:
                raise RuntimeError("pyautogui is not available")
            return getattr(pyautogui, name)(*a, **k)
        return call

    def _expand(p):
        return os.path.expanduser(str(p))

    def list_dir(p="~/Desktop"):
        return sorted(os.listdir(_expand(p)))

    def exists(p):
        return os.path.exists(_expand(p))

    def is_dir(p):
        return os.path.isdir(_expand(p))

    def file_size(p):
        return os.path.getsize(_expand(p))

    def join(*parts):
        return os.path.join(*[str(x) for x in parts])

    def sleep(seconds):
        _time.sleep(min(max(float(seconds), 0.0), 10.0))

    safe_builtins = {
        "print": print,
        "len": len, "str": str, "int": int, "float": float,
        "bool": bool, "list": list, "dict": dict, "tuple": tuple,
        "range": range, "enumerate": enumerate, "sorted": sorted,
        "max": max, "min": min, "sum": sum, "abs": abs, "round": round,
        "zip": zip, "any": any, "all": all,
    }
    sandbox = {"__builtins__": safe_builtins,
               "DESKTOP": str(_get_desktop()),
               "list_dir": list_dir, "exists": exists, "is_dir": is_dir,
               "file_size": file_size, "join": join, "sleep": sleep}
    for name in ("hotkey", "press", "write", "click", "double_click", "right_click",
                 "move_to", "scroll", "screen_size", "mouse_position"):
        real = {"double_click": "doubleClick", "right_click": "rightClick",
                "move_to": "moveTo", "screen_size": "size",
                "mouse_position": "position"}.get(name, name)
        sandbox[name] = _pg(real)
    return sandbox


_MAX_REVIEWABLE_CODE = 1100          # the HUD banner shows up to 1200 chars
# Plain data methods only (strings, lists, dicts). Everything else is refused.
_SAFE_ATTRS = frozenset({
    "append", "extend", "insert", "pop", "sort", "reverse", "count", "index",
    "items", "keys", "values", "get", "update", "setdefault",
    "lower", "upper", "strip", "lstrip", "rstrip", "split", "rsplit", "join",
    "startswith", "endswith", "replace", "find", "title", "capitalize",
    "isdigit", "isalpha", "splitlines", "zfill",
})

_BANNED_CALLS = frozenset({
    "exec", "eval", "compile", "open", "getattr", "setattr", "delattr", "globals",
    "locals", "vars", "__import__", "input", "breakpoint", "help", "memoryview",
    "type", "object", "super", "classmethod", "staticmethod", "property",
    "hasattr", "dir", "id", "hash", "iter", "next", "callable", "chr", "ord",
})


def validate_generated_code(code: str) -> str | None:
    """Constrained interface for model-generated desktop code (Phase 2 /
    P2-05). Returns a reason to refuse, or None when the code may be SHOWN
    to the owner for approval. A restricted globals dict alone is not a
    sandbox: dunder attribute walks (`().__class__.__subclasses__()`) escape
    it, so any underscore-prefixed name or attribute is rejected outright,
    as are imports and dynamic-execution builtins. The owner still approves
    the full code on the HUD; nothing runs on validation alone."""
    import ast
    if len(code) > _MAX_REVIEWABLE_CODE:
        return f"generated code is {len(code)} characters; too long to review in full"
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        return f"generated code does not parse ({e.msg})"
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return "generated code contains an import"
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef,
                             ast.Await, ast.Yield, ast.YieldFrom)):
            return f"generated code uses {type(node).__name__}"
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return f"generated code accesses a private attribute ({node.attr})"
        if isinstance(node, ast.Attribute) and node.attr not in _SAFE_ATTRS:
            # ALLOWLIST (review C1): non-underscore attributes such as
            # gen.gi_frame.f_back.f_globals or str.mro also escape.
            return f"generated code uses attribute .{node.attr} (not allowed)"
        if isinstance(node, (ast.GeneratorExp, ast.Lambda, ast.Try, ast.With)):
            return f"generated code uses {type(node).__name__}"
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            return f"generated code uses a private name ({node.id})"
        if isinstance(node, ast.Name) and node.id in _BANNED_CALLS:
            # Any USE, not only a direct call: `g = getattr; g(...)` (review C1).
            return f"generated code uses {node.id}"
        if isinstance(node, ast.Attribute) and node.attr in ("format", "format_map"):
            # "{0.__class__}".format(x) walks attributes from a string.
            return f"generated code uses str.{node.attr}"
        if isinstance(node, ast.Attribute) and node.attr in ("unlink", "rmdir", "rmtree",
                                                               "remove", "write_text",
                                                               "write_bytes", "rename", "replace"):
            return f"generated code uses {node.attr}"
    return None


def _execute_generated_code(code: str, player=None) -> str:
    if not code or code.strip() == "UNSAFE":
        return _refused("This action cannot be performed safely.")

    # Kod temizleme
    if code.startswith("```"):
        lines = code.split("\n")
        code  = "\n".join(lines[1:-1]).strip()

    # LLM-generated code must never run unreviewed. FAIL CLOSED: with no HUD
    # bound there is nobody to ask, so nothing executes. Not bypassed by trust.
    try:
        from core import confirm as _confirm
    except Exception:
        _confirm = None  # type: ignore
    if _confirm is None or not _confirm.is_bound():
        return _refused("Desktop action refused: no confirmation interface is "
                "available, so the generated code was not run.")
    why = validate_generated_code(code)
    if why:
        return _refused(f"Desktop action refused: {why}.")
    return _confirm.request(
        key=f"desktop-exec-{hash(code) & 0xffff}",
        title="Run generated desktop automation (review ALL of it)",
        detail=code,                                  # the full code, never truncated
        run=lambda: _exec_generated(code),
        tool="desktop_control", args={"code": code},
    )


def _exec_generated(code: str) -> str:
    why = validate_generated_code(code)          # re-checked at run time
    if why:
        return _refused(f"Desktop action refused: {why}.")
    sandbox      = _build_sandbox()
    output_lines = []
    sandbox["__builtins__"]["print"] = lambda *a: output_lines.append(" ".join(str(x) for x in a))

    try:
        exec(compile(code, "<jarvis_desktop>", "exec"), sandbox)
        return "\n".join(output_lines) if output_lines else "Done."
    except Exception as e:
        print(f"[Desktop] Exec error: {e}\nCode:\n{code[:300]}")
        return f"Execution error: {e}"


def _ask_gemini_for_desktop_action(task: str) -> str:

    from google import genai as _genai

    desktop = str(_get_desktop())

    os_specific = ""
    if _OS == "Windows":
        os_specific = "- (no Windows-specific helpers)"
    elif _OS == "Darwin":
        os_specific = "- no other functions exist"
    else:
        os_specific = "- no other functions exist"

    prompt = f"""You are a desktop automation assistant.
Current OS: {_OS}
Desktop path: {desktop}

Generate safe Python code to accomplish the task below.
Available functions ONLY (no modules, no imports):
- hotkey(*keys), press(key), write(text), click(x, y), double_click(x, y),
  right_click(x, y), move_to(x, y), scroll(n), screen_size(), mouse_position()
- list_dir(path), exists(path), is_dir(path), file_size(path), join(*parts)
  (read-only file inspection; DESKTOP is the desktop path)
- sleep(seconds)   (max 10 s)
- print(...) to report results
{os_specific}

Hard rules:
- NO file deletion (no unlink, no rmtree, no remove)
- NO subprocess calls
- NO exec() or eval() inside the code
- NO import statements (modules are pre-injected)
- NO file write operations except explicitly requested
- If task cannot be done safely with these tools, output exactly: UNSAFE

Output ONLY the Python code. No explanation, no markdown, no backticks.

Task: {task}"""

    try:
        from core import gemini
        response = gemini.call(prompt, tier=gemini.SMART, timeout_ms=30_000)
        if response is None:
            return "ERROR: every Gemini model on the ladder failed"
        code = (response.text or "").strip()
        if code.startswith("```"):
            lines = code.split("\n")
            code  = "\n".join(lines[1:-1]).strip()
        return code
    except Exception as e:
        return f"ERROR: {e}"

def set_wallpaper(image_path: str) -> str:
    path = Path(image_path).expanduser().resolve()
    if not path.exists():
        return f"Image not found: {image_path}"
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".bmp", ".webp"}:
        return f"Unsupported format: {path.suffix}. Use jpg, png, bmp or webp."

    try:
        if _OS == "Windows":
            import ctypes
            if path.suffix.lower() in {".webp", ".png"}:
                try:
                    from PIL import Image
                    bmp_path = Path(tempfile.mktemp(suffix=".bmp"))
                    Image.open(path).convert("RGB").save(bmp_path, "BMP")
                    path = bmp_path
                except ImportError:
                    pass 
            ctypes.windll.user32.SystemParametersInfoW(20, 0, str(path), 3)
            return f"Wallpaper set: {path.name}"

        elif _OS == "Darwin":
            # Path passed as argv data, not spliced into AppleScript source.
            subprocess.run(
                ["osascript",
                 "-e", "on run argv",
                 "-e", 'tell application "System Events" to tell every desktop to '
                       'set picture to POSIX file (item 1 of argv)',
                 "-e", "end run",
                 str(path)],
                capture_output=True)
            return f"Wallpaper set: {path.name}"

        else:
            desktop_env = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
            uri = f"file://{path}"

            if "gnome" in desktop_env or "unity" in desktop_env:
                subprocess.run([
                    "gsettings", "set", "org.gnome.desktop.background",
                    "picture-uri", uri
                ], capture_output=True)
                subprocess.run([
                    "gsettings", "set", "org.gnome.desktop.background",
                    "picture-uri-dark", uri
                ], capture_output=True)

            elif "kde" in desktop_env:
                # KDE Plasma
                script = f"""
var allDesktops = desktops();
for (var i = 0; i < allDesktops.length; i++) {{
    d = allDesktops[i];
    d.wallpaperPlugin = "org.kde.image";
    d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
    d.writeConfig("Image", "file://{path}");
}}
"""
                subprocess.run(
                    ["qdbus", "org.kde.plasmashell", "/PlasmaShell",
                     "org.kde.PlasmaShell.evaluateScript", script],
                    capture_output=True
                )

            elif "xfce" in desktop_env:
                subprocess.run([
                    "xfconf-query", "-c", "xfce4-desktop",
                    "-p", "/backdrop/screen0/monitor0/workspace0/last-image",
                    "-s", str(path)
                ], capture_output=True)

            else:
                result = subprocess.run(
                    ["feh", "--bg-scale", str(path)],
                    capture_output=True
                )
                if result.returncode != 0:
                    return (
                        f"Could not set wallpaper automatically on {desktop_env}. "
                        f"Try manually or install 'feh'."
                    )

            return f"Wallpaper set: {path.name}"

    except Exception as e:
        return f"Could not set wallpaper: {e}"


def set_wallpaper_from_url(url: str) -> str:
    try:
        import urllib.request
        suffix = Path(url.split("?")[0]).suffix or ".jpg"
        tmp    = Path(tempfile.mktemp(suffix=suffix))
        urllib.request.urlretrieve(url, str(tmp))
        result = set_wallpaper(str(tmp))
        try:
            tmp.unlink()
        except Exception:
            pass
        return result
    except Exception as e:
        return f"Could not download wallpaper: {e}"


def get_current_wallpaper() -> str:
    try:
        if _OS == "Windows":
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop"
            )
            val, _ = winreg.QueryValueEx(key, "Wallpaper")
            winreg.CloseKey(key)
            return f"Current wallpaper: {val}"

        elif _OS == "Darwin":
            script = (
                'tell application "System Events" to get picture of desktop 1'
            )
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True
            )
            return f"Current wallpaper: {result.stdout.strip()}"

        else:
            desktop_env = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
            if "gnome" in desktop_env or "unity" in desktop_env:
                result = subprocess.run(
                    ["gsettings", "get", "org.gnome.desktop.background", "picture-uri"],
                    capture_output=True, text=True
                )
                return f"Current wallpaper: {result.stdout.strip()}"
            return "Wallpaper path retrieval not supported for this desktop environment."

    except Exception as e:
        return f"Could not get wallpaper: {e}"

FILE_TYPE_MAP = {
    "Images":      {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".heic"},
    "Documents":   {".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx",
                    ".ppt", ".pptx", ".csv", ".odt", ".ods", ".odp"},
    "Videos":      {".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".webm", ".m4v"},
    "Music":       {".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a"},
    "Archives":    {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
    "Code":        {".py", ".js", ".ts", ".html", ".css", ".json", ".xml",
                    ".cpp", ".java", ".cs", ".go", ".rs", ".sh", ".php"},
    "Executables": {".exe", ".msi", ".bat", ".cmd", ".sh", ".appimage", ".deb", ".rpm"},
}

_SKIP_EXTENSIONS = {
    "Windows": {".lnk", ".url"},
    "Darwin":  {".webloc"},
    "Linux":   {".desktop"},
}


def organize_desktop(mode: str = "by_type") -> str:
    desktop       = _get_desktop()
    skip_exts     = _SKIP_EXTENSIONS.get(_OS, set())
    moved, skipped = [], []

    for item in desktop.iterdir():
        if item.is_dir() or item.name.startswith("."):
            continue
        if item.suffix.lower() in skip_exts:
            continue

        if mode == "by_date":
            mtime       = datetime.fromtimestamp(item.stat().st_mtime)
            folder_name = mtime.strftime("%Y-%m")
        else:
            ext         = item.suffix.lower()
            folder_name = "Others"
            for folder, exts in FILE_TYPE_MAP.items():
                if ext in exts:
                    folder_name = folder
                    break

        target_dir = desktop / folder_name
        target_dir.mkdir(exist_ok=True)
        new_path = target_dir / item.name

        if new_path.exists():
            skipped.append(item.name)
            continue

        shutil.move(str(item), str(new_path))
        moved.append(f"{item.name} → {folder_name}/")

    result = f"Desktop organized ({mode}): {len(moved)} files moved."
    if moved:
        result += "\n" + "\n".join(moved[:8])
        if len(moved) > 8:
            result += f"\n... and {len(moved) - 8} more."
    if skipped:
        result += f"\n{len(skipped)} file(s) skipped (name conflict)."
    return result


def list_desktop() -> str:
    desktop = _get_desktop()
    items   = []
    for item in sorted(desktop.iterdir()):
        if item.name.startswith("."):
            continue
        if item.is_dir():
            try:
                count = len(list(item.iterdir()))
            except PermissionError:
                count = "?"
            items.append(f"📁 {item.name}/ ({count} items)")
        else:
            size     = item.stat().st_size
            size_str = (
                f"{size / 1024:.1f} KB" if size < 1024 * 1024
                else f"{size / 1024 / 1024:.1f} MB"
            )
            items.append(f"📄 {item.name} ({size_str})")

    if not items:
        return "Desktop is empty."
    return f"Desktop ({len(items)} items):\n" + "\n".join(items)


def clean_desktop() -> str:
    desktop     = _get_desktop()
    skip_exts   = _SKIP_EXTENSIONS.get(_OS, set())
    today       = datetime.now().strftime("%Y-%m-%d")
    archive_dir = desktop / f"Desktop Archive {today}"
    archive_dir.mkdir(exist_ok=True)

    moved = 0
    for item in desktop.iterdir():
        if item.is_dir() or item.name.startswith("."):
            continue
        if item.suffix.lower() in skip_exts:
            continue
        new_path = archive_dir / item.name
        if not new_path.exists():
            shutil.move(str(item), str(new_path))
            moved += 1

    return f"Desktop cleaned: {moved} files archived to '{archive_dir.name}'."


def get_desktop_stats() -> str:
    desktop    = _get_desktop()
    files      = [i for i in desktop.iterdir() if i.is_file()]
    folders    = [i for i in desktop.iterdir() if i.is_dir()]
    total_size = sum(f.stat().st_size for f in files if f.exists())
    size_str   = (
        f"{total_size / 1024:.1f} KB" if total_size < 1024 * 1024
        else f"{total_size / 1024 / 1024:.1f} MB"
    )
    return (
        f"Desktop stats ({_OS}):\n"
        f"  Files   : {len(files)}\n"
        f"  Folders : {len(folders)}\n"
        f"  Size    : {size_str}\n"
        f"  Path    : {desktop}"
    )

def desktop_control(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """
    parameters:
        action : wallpaper | wallpaper_url | current_wallpaper |
                 organize  | clean | list | stats |
                 task (AI-powered)
        path   : image path for 'wallpaper'
        url    : image URL for 'wallpaper_url'
        mode   : 'by_type' or 'by_date' for 'organize'
        task   : natural language description for AI-powered actions
    """
    params = parameters or {}
    action = params.get("action", "").lower().strip()
    task   = params.get("task", "").strip()

    if player:
        player.write_log(f"[desktop] {action or task[:40]}")

    try:
        if action == "wallpaper":
            path = params.get("path", "")
            return set_wallpaper(path) if path else "No image path provided."

        elif action == "wallpaper_url":
            url = params.get("url", "")
            return set_wallpaper_from_url(url) if url else "No URL provided."

        elif action == "current_wallpaper":
            return get_current_wallpaper()

        elif action == "organize":
            return organize_desktop(params.get("mode", "by_type"))

        elif action == "clean":
            return clean_desktop()

        elif action == "list":
            return list_desktop()

        elif action == "stats":
            return get_desktop_stats()

        elif action == "task" or task:
            actual_task = task or params.get("description", "")
            if not actual_task:
                return "Please describe what you want to do on the desktop."

            print(f"[Desktop] Asking Gemini: {actual_task}")
            if player:
                player.write_log("[Desktop] Generating action...")

            code = _ask_gemini_for_desktop_action(actual_task)
            return _execute_generated_code(code, player=player)

        else:
            if action:
                code = _ask_gemini_for_desktop_action(action)
                return _execute_generated_code(code, player=player)
            return "No action or task specified."

    except Exception as e:
        print(f"[Desktop] Error: {e}")
        return f"Desktop control error: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "desktop_control",
    "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"
            },
            "path": {
                "type": "STRING",
                "description": "Image path for wallpaper"
            },
            "url": {
                "type": "STRING",
                "description": "Image URL for wallpaper_url"
            },
            "mode": {
                "type": "STRING",
                "description": "by_type or by_date for organize"
            },
            "task": {
                "type": "STRING",
                "description": "Natural language desktop task"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": desktop_control,
}
