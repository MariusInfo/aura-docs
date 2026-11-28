from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Optional

_WEBVIEW2_LOW_MEM_ARGS = (
    "--num-raster-threads=1 "
    "--disk-cache-size=26214400 "
    "--js-flags=--max-old-space-size=192 "
    "--disable-background-networking "
    "--disable-features=ElasticOverscroll,Translate,OptimizationHints,MediaRouter,BackForwardCache"
)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def apply_webview2_startup_flags() -> None:
    if os.name != "nt":
        return
    existing = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    if "--num-raster-threads=" not in existing:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            f"{existing} {_WEBVIEW2_LOW_MEM_ARGS}".strip() if existing else _WEBVIEW2_LOW_MEM_ARGS
        )


def _setup_win32_mem_funcs():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.argtypes = []
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
    k32.SetProcessWorkingSetSize.restype = wintypes.BOOL
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    return k32


def _collect_process_tree_pids(k32, root_pid: int) -> list[int]:
    if root_pid <= 0:
        return []
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return [root_pid]
    children_map: dict[int, list[int]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                children_map.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    out: list[int] = []
    seen: set[int] = set()
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        out.append(pid)
        for child in children_map.get(pid, ()):
            if child not in seen:
                stack.append(child)
    return out


class WebViewMemoryManager:
    def __init__(self) -> None:
        self._form = None
        self._browser_pid: int = 0

    def attach(self, form) -> None:
        self._form = form
        try:
            for ctrl in form.Controls:
                core = getattr(ctrl, "CoreWebView2", None)
                if core is not None:
                    self._browser_pid = int(getattr(core, "BrowserProcessId", 0) or 0)
                    break
        except Exception:
            pass

    def trim_process_tree(self) -> dict[str, int]:
        if os.name != "nt":
            return {"trimmed_processes": 0, "browser_pid": 0}
        trimmed = 0
        try:
            k32 = _setup_win32_mem_funcs()
            neg1 = ctypes.c_size_t(-1).value
            if k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), neg1, neg1):
                trimmed += 1
            if self._browser_pid > 0:
                for pid in _collect_process_tree_pids(k32, self._browser_pid):
                    h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                    if h:
                        try:
                            if k32.SetProcessWorkingSetSize(h, neg1, neg1):
                                trimmed += 1
                        finally:
                            k32.CloseHandle(h)
        except Exception:
            pass
        return {"trimmed_processes": trimmed, "browser_pid": self._browser_pid}


webview_memory = WebViewMemoryManager()
