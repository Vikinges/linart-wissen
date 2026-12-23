"""LinArt Wissen as a desktop program: the same local server as server.py, shown in its own window (WebView2).

Closing the window ends the program. A second start brings the open window to the front.
"""
from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

TITLE = "LinArt Wissen"
MUTEX = "LinArtWissenApp"      # also used by the installer to detect a running program
LOG_DIR = Path(os.environ.get("WISSEN_DATA") or Path(os.environ["LOCALAPPDATA"]) / TITLE)

LOADING = """<!doctype html><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px;
background:#161a20;color:#8b97a4;font:14px "Segoe UI",sans-serif}
b{color:#dde4ea;font-size:22px;letter-spacing:.08em;font-weight:600} b span{color:#8b97a4;font-weight:400}
i{width:26px;height:26px;border:3px solid #2e3742;border-top-color:#6cd3e6;border-radius:50%;animation:s 1s linear infinite}
@keyframes s{to{transform:rotate(360deg)}}</style><b>LINART <span>WISSEN</span></b><i></i>"""


def redirect_output() -> None:
    """A windowed exe has no console; uvicorn needs a real stream."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    f = open(LOG_DIR / "app.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


def message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)


def focus_existing() -> None:
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    h = u.FindWindowW(None, TITLE)
    if h:
        u.ShowWindow(ctypes.c_void_p(h), 9)
        u.SetForegroundWindow(ctypes.c_void_p(h))


def free_port(preferred: int) -> int:
    for p in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free port")


class Api:
    """Functions the page can call (window.pywebview.api)."""

    def pick_folder(self):
        import webview
        dialog = getattr(webview, "FileDialog", None)
        r = webview.windows[0].create_file_dialog(dialog.FOLDER if dialog else webview.FOLDER_DIALOG)
        return r[0] if r else None


def serve(port: int, failed: list) -> None:
    try:
        import uvicorn
        import server
        uvicorn.run(server.app, host="127.0.0.1", port=port, log_level="warning")
    except BaseException:
        traceback.print_exc()
        failed.append(traceback.format_exc(limit=1))


def wait_ready(port: int, failed: list, seconds: int = 120) -> bool:
    end = time.time() + seconds
    while time.time() < end and not failed:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=2):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main() -> None:
    k = ctypes.windll.kernel32
    mutex = k.CreateMutexW(None, False, MUTEX)  # noqa: F841 - held until the process ends
    if k.GetLastError() == 183:
        focus_existing()
        return
    redirect_output()
    port, failed = free_port(int(os.environ.get("WISSEN_PORT", "7890"))), []
    (LOG_DIR / "port.txt").write_text(str(port))
    threading.Thread(target=serve, args=(port, failed), daemon=True).start()
    url = f"http://127.0.0.1:{port}/"

    def open_page(window) -> None:
        if wait_ready(port, failed):
            window.load_url(url)
        else:
            message("LinArt Wissen: start failed.\n\n" + str(LOG_DIR / "app.log"))
            window.destroy()

    try:
        import webview
        w = webview.create_window(TITLE, html=LOADING, js_api=Api(), width=1400, height=880, min_size=(900, 600),
                                  background_color="#161a20", text_select=True)
        webview.start(open_page, w, gui="edgechromium")
    except Exception:   # no WebView2 on this PC: use the normal browser
        traceback.print_exc()
        import webbrowser
        if wait_ready(port, failed):
            webbrowser.open(url)
            message(f"LinArt Wissen is running: {url}\n\nOK = quit / beenden / закрыть")
    os._exit(0)


if __name__ == "__main__":
    main()
