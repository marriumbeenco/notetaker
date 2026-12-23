"""Notetaker launcher: what the Desktop / Start menu icon runs.

- If the app is not running yet, starts it in the background (no black window)
  and shows a small "Starting…" window until it is ready.
- Then opens the app in its own window (Chrome or Edge "app" mode).
- If it is already running, just opens the window.
The app keeps running after the window is closed (so long meetings can finish
processing); use "Quit app" inside the app to stop it.
"""
import json
import os
import subprocess
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "http://localhost:8000"
STATUS_URL = "http://127.0.0.1:8000/api/status"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
LOG_DIR = ROOT / "logs"

BROWSERS = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]


def app_running() -> bool:
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=1.5) as r:
            return "groq" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def port_taken_by_something_else() -> bool:
    try:
        urllib.request.urlopen(STATUS_URL, timeout=1.5)
        return True            # something answered, but it is not Notetaker
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def start_server() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    log = open(LOG_DIR / "server.log", "a", encoding="utf-8")
    log.write(f"\n===== started {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    log.flush()
    flags = 0x08000000 | 0x00000200   # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
                     cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)


def open_window() -> None:
    for b in BROWSERS:
        if b.exists():
            subprocess.Popen([str(b), f"--app={URL}", "--window-size=1200,900"],
                             creationflags=0x08000000, close_fds=True)
            return
    webbrowser.open(URL)


def message(title: str, text: str) -> None:
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(title, text)
    root.destroy()


def main() -> None:
    if app_running():
        open_window()
        return
    if not (ROOT / ".env").exists():
        # first start on a new computer: make the settings file from the example and open it
        import shutil
        shutil.copy(ROOT / ".env.example", ROOT / ".env")
        message("Notetaker", "First start: a settings file (.env) was created and will open in Notepad.\n"
                             "Paste your API keys into it, save it, then start Notetaker again.")
        subprocess.Popen(["notepad.exe", str(ROOT / ".env")], close_fds=True)
        return
    if port_taken_by_something_else():
        message("Notetaker", "Another program is using port 8000, so Notetaker can't start.\n"
                             "Close that program (or restart the computer) and try again.")
        return

    start_server()

    # small "Starting…" window while the app loads (usually 10-30 seconds)
    import tkinter as tk
    root = tk.Tk()
    root.title("Notetaker")
    root.resizable(False, False)
    w, h = 340, 120
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")
    tk.Label(root, text="Notetaker", font=("Segoe UI", 14, "bold")).pack(pady=(18, 4))
    label = tk.Label(root, text="Starting… this takes up to 30 seconds", font=("Segoe UI", 10))
    label.pack()
    result = {"ok": False}

    def wait():
        for _ in range(120):            # up to 2 minutes
            if app_running():
                result["ok"] = True
                break
            time.sleep(1)
        root.after(0, root.destroy)

    threading.Thread(target=wait, daemon=True).start()
    root.mainloop()

    if result["ok"]:
        open_window()
    else:
        message("Notetaker", "The app did not start. Details are in:\n" + str(LOG_DIR / "server.log"))


if __name__ == "__main__":
    main()
