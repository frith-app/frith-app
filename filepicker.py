"""The operating system's own file/folder chooser, shown on the computer Shiel runs on.

Only meaningful when the person using the page is sitting at that computer, so callers must
check that the request is local (see server.local_request_ok) before calling pick(). The
"Browse…" buttons in Settings and Setup use it to fill in a path instead of typing it.

macOS uses osascript, Windows uses PowerShell (System.Windows.Forms), and Linux uses zenity or
kdialog, whichever is installed.
"""
import os
import shutil
import subprocess
import sys
import threading

KINDS = ("folder", "file")
TIMEOUT = 600   # seconds a chooser may stay open before it is abandoned

_lock = threading.Lock()


class PickerError(Exception):
    """The chooser can't be shown, or failed; the message is safe to show the user."""


class PickerBusy(PickerError):
    """A chooser is already open."""


def _linux_tool():
    for name in ("zenity", "kdialog"):
        if shutil.which(name):
            return name
    return None


def available():
    """True when this computer can show a chooser (a desktop session and the tool for it)."""
    if sys.platform == "darwin":
        return shutil.which("osascript") is not None
    if sys.platform.startswith("win"):
        return shutil.which("powershell") is not None or shutil.which("pwsh") is not None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    return _linux_tool() is not None


def _clean_title(title, kind):
    t = " ".join(str(title or "").split())[:120]
    return t or ("Choose a folder" if kind == "folder" else "Choose a file")


def _start_dir(start):
    """An existing folder to open the chooser in, from a path the user may have typed."""
    if not isinstance(start, str) or not start.strip():
        return None
    p = os.path.expanduser(start.strip())
    for _ in range(64):
        if os.path.isdir(p):
            return os.path.abspath(p)
        parent = os.path.dirname(p)
        if not parent or parent == p:
            return None
        p = parent
    return None


def _as_quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _command(kind, title, start):
    """(argv, env_extra) for the platform's chooser."""
    if sys.platform == "darwin":
        what = "folder" if kind == "folder" else "file"
        default = f" default location (POSIX file {_as_quote(start)})" if start else ""
        script = f"POSIX path of (choose {what} with prompt {_as_quote(title)}{default})"
        return ["osascript", "-e", "tell me to activate", "-e", script]
    if sys.platform.startswith("win"):
        ps = shutil.which("powershell") or shutil.which("pwsh")
        init = (start or "").replace("'", "''")
        t = title.replace("'", "''")
        if kind == "folder":
            body = ("$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    f"$d.Description = '{t}'; $d.ShowNewFolderButton = $true; "
                    f"if ('{init}') {{ $d.SelectedPath = '{init}' }}; "
                    "if ($d.ShowDialog() -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }")
        else:
            body = ("$d = New-Object System.Windows.Forms.OpenFileDialog; "
                    f"$d.Title = '{t}'; "
                    f"if ('{init}') {{ $d.InitialDirectory = '{init}' }}; "
                    "if ($d.ShowDialog() -eq 'OK') { [Console]::Out.Write($d.FileName) }")
        script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                  "Add-Type -AssemblyName System.Windows.Forms; " + body)
        return [ps, "-NoProfile", "-STA", "-Command", script]
    tool = _linux_tool()
    if tool == "zenity":
        argv = ["zenity", "--file-selection", f"--title={title}"]
        if kind == "folder":
            argv.append("--directory")
        if start:
            argv.append(f"--filename={start.rstrip('/')}/")
        return argv
    if tool == "kdialog":
        flag = "--getexistingdirectory" if kind == "folder" else "--getopenfilename"
        return ["kdialog", flag, start or os.path.expanduser("~"), "--title", title]
    raise PickerError("No file chooser found. Install zenity or kdialog, or type the path.")


def _clean_output(raw):
    text = raw.decode("utf-8", "replace").strip()
    if len(text) > 1:
        text = text.rstrip("/\\") if not (len(text) == 3 and text[1] == ":") else text
    return text or None


def pick(kind="folder", title="", start=None):
    """Show the chooser and return the chosen absolute path, or None when it was cancelled."""
    if kind not in KINDS:
        raise PickerError("Choose either a folder or a file.")
    if not available():
        raise PickerError("This computer can't show a file chooser. Type the path instead.")
    title = _clean_title(title, kind)
    argv = _command(kind, title, _start_dir(start))
    if not _lock.acquire(blocking=False):
        raise PickerBusy("A file chooser is already open.")
    try:
        try:
            out = subprocess.run(argv, capture_output=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise PickerError("The file chooser was left open too long.") from None
        except OSError as exc:
            raise PickerError(f"Couldn't open the file chooser: {exc}") from None
    finally:
        _lock.release()
    if out.returncode == 0:
        return _clean_output(out.stdout)
    err = out.stderr.decode("utf-8", "replace")
    # osascript says -128 when cancelled; zenity and kdialog exit 1; PowerShell prints nothing
    if "-128" in err or "cancel" in err.lower() or not err.strip():
        return None
    raise PickerError(f"The file chooser failed: {err.strip()[:200]}")
