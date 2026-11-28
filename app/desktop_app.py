from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

if not getattr(sys, "frozen", False):
    _dev_root = Path(__file__).resolve().parent.parent
    if str(_dev_root) not in sys.path:
        sys.path.insert(0, str(_dev_root))

from app.paths import ICO_PATH, RUNTIME_DIR  # noqa: E402
from app.storage import ensure_app_icon, load_settings  # noqa: E402
from app.version import APP_NAME, APP_VERSION  # noqa: E402

WINDOW_TITLE = f"{APP_NAME} v{APP_VERSION} — PDF Studio • Conversii • OCR Offline • Inspector"
APP_ID = "AuraDocs.Pro.DesktopSuite.1"

_MAIN_FORM = None


def find_free_port(preferred: int = 8791) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def set_native_titlebar_theme(theme: str = "dark") -> None:
    """Dynamically syncs Windows 11/10 DWM titlebar color with Dark / Light UI theme."""
    if os.name != "nt" or _MAIN_FORM is None:
        return
    try:
        import System  # type: ignore

        form = _MAIN_FORM
        if getattr(form, "IsDisposed", False) or not getattr(form, "IsHandleCreated", False):
            return

        is_dark = (theme or "dark").lower() != "light"

        def _apply() -> None:
            try:
                if getattr(form, "IsDisposed", False):
                    return
                hwnd = int(form.Handle.ToInt64())
                dwmapi = ctypes.windll.dwmapi
                dark_val = ctypes.c_int(1 if is_dark else 0)
                dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
                )
                # COLORREF 0x00BBGGRR: dark #080a0f -> 0x000F0A08, light #f1f5f9 -> 0x00F9F5F1
                cap_col = ctypes.c_int(0x000F0A08 if is_dark else 0x00F9F5F1)
                dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col)
                )
            except Exception:
                pass

        form.BeginInvoke(System.Action(_apply))
    except Exception:
        pass


def apply_windows_chrome(window) -> None:
    global _MAIN_FORM
    if os.name != "nt":
        return
    try:
        from webview.platforms import winforms
        import System  # type: ignore

        form = None
        for _ in range(40):
            forms = list(winforms.BrowserView.instances.values())
            if forms and getattr(forms[0], "IsHandleCreated", False):
                form = forms[0]
                break
            time.sleep(0.05)

        if form is None or getattr(form, "IsDisposed", False):
            return

        _MAIN_FORM = form
        initial_theme = load_settings().get("theme", "dark")

        def _on_ui_thread() -> None:
            try:
                from app.webview_memory import webview_memory
                webview_memory.attach(form)
            except Exception:
                pass
            set_native_titlebar_theme(initial_theme)

        form.BeginInvoke(System.Action(_on_ui_thread))
    except Exception:
        pass


def start_backend(port: int) -> None:
    import uvicorn
    from app.server import app

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def wait_for_backend(port: int) -> None:
    url = f"http://127.0.0.1:{port}/api/health"
    for _ in range(120):
        try:
            with urllib.request.urlopen(url, timeout=0.6) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.1)


def main() -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    log_path = RUNTIME_DIR / "desktop.log"
    if sys.stdout is None or sys.stderr is None:
        lf = open(log_path, "a", encoding="utf-8")
        sys.stdout = lf
        sys.stderr = lf

    try:
        ensure_app_icon()
    except Exception:
        pass

    _mutex_handle = None
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
            _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, "AuraDocsProSingleInstanceMutex")
        except Exception:
            pass

    port = find_free_port(8791)
    server_thread = threading.Thread(target=start_backend, args=(port,), daemon=True)
    server_thread.start()
    wait_for_backend(port)

    if "--self-test" in sys.argv:
        import pymupdf  # noqa: F401
        import rapidocr  # noqa: F401
        import webview as _wv  # noqa: F401

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=4.0) as r:
            assert r.status == 200
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=4.0) as r:
            assert r.status == 200
        print("AURA_DOCS_SELF_TEST_OK")
        os._exit(0)

    import webview
    from app.webview_memory import apply_webview2_startup_flags

    apply_webview2_startup_flags()
    wv_storage = RUNTIME_DIR / "webview2"
    wv_storage.mkdir(parents=True, exist_ok=True)

    initial_theme = load_settings().get("theme", "dark")
    bg_hex = "#f4f7fb" if initial_theme == "light" else "#080a0f"

    win = webview.create_window(
        WINDOW_TITLE,
        url=f"http://127.0.0.1:{port}",
        width=1380,
        height=880,
        min_size=(1060, 680),
        background_color=bg_hex,
        text_select=True,
    )
    win.events.shown += lambda: apply_windows_chrome(win)
    webview.start(
        gui="edgechromium",
        debug=False,
        private_mode=False,
        storage_path=str(wv_storage),
        icon=str(ICO_PATH) if ICO_PATH.exists() else None,
    )
    if _mutex_handle and os.name == "nt":
        try:
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        except Exception:
            pass
    os._exit(0)


if __name__ == "__main__":
    main()
