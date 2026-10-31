"""Memory of the visual tests (review round 3, step 4): measurement and leak cleanup.

* ``rss_mb()``: working set (current, peak) of the pytest process, in MB (Windows ``GetProcessMemoryInfo``; elsewhere ``resource``).
* ``children_rss_mb()``: summed working set of the processes started by pytest (the Playwright driver and the Chromium processes), in MB.
* ``record(...)``: one CSV line per test when ``KABAL_MEM_REPORT`` names a file (opt-in: the child-process query takes about a second).

No dependency is added: the measurement uses ctypes and PowerShell's ``Get-CimInstance`` on Windows.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path


def rss_mb() -> tuple[float, float]:
    """``(current, peak)`` working set of this process in MB."""
    if sys.platform == "win32":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ]  # fmt: skip

        c = Counters()
        c.cb = ctypes.sizeof(c)
        psapi = ctypes.WinDLL("psapi")
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.WorkingSetSize / 2**20, c.PeakWorkingSetSize / 2**20
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    return peak, peak


def children_rss_mb() -> tuple[float, int]:
    """``(summed working set in MB, number of processes)`` of every process descending from this one (browser, driver)."""
    if sys.platform != "win32":
        return 0.0, 0
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,WorkingSetSize | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, check=False,
        ).stdout  # fmt: skip
        rows = json.loads(out or "[]")
    except Exception:  # noqa: BLE001 - a measurement must never fail a test
        return float("nan"), 0
    kids: dict[int, list[dict]] = {}
    for r in rows:
        kids.setdefault(int(r.get("ParentProcessId") or 0), []).append(r)
    total, n, todo = 0.0, 0, [os.getpid()]
    while todo:
        pid = todo.pop()
        for r in kids.get(pid, []):
            total += float(r.get("WorkingSetSize") or 0) / 2**20
            n += 1
            todo.append(int(r["ProcessId"]))
    return total, n


def record(nodeid: str, phase: str) -> None:
    """Append ``file,test,phase,pytest_mb,pytest_peak_mb,children_mb,n_children`` to ``$KABAL_MEM_REPORT`` (nothing when it is unset)."""
    target = os.environ.get("KABAL_MEM_REPORT")
    if not target:
        return
    try:
        cur, peak = rss_mb()
        kids, n = children_rss_mb()
    except Exception:  # noqa: BLE001 - a measurement must never fail a test
        return
    path = Path(target)
    new = not path.exists()
    with path.open("a", encoding="utf-8") as fh:
        if new:
            fh.write("file,test,phase,pytest_mb,pytest_peak_mb,children_mb,n_children\n")
        file, _, test = nodeid.partition("::")
        fh.write(f"{file},{test.replace(',', ';')},{phase},{cur:.0f},{peak:.0f},{kids:.0f},{n}\n")
