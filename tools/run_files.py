"""Run test files one per pytest process, with a deadline per file, one log per file and a summary table.

Usage (from the repository root, Kabal closed):

    uv run python tools/run_files.py tests/test_a.py tests/test_visual_b.py
    uv run python tools/run_files.py --from-file test-artifacts/logs/2026-11-22/1122c_remaining.txt
    uv run python tools/run_files.py --tag night --deadline 1800 tests/test_x.py
    uv run --with psutil python tools/run_files.py ...      # adds the peak memory of each pytest process

* A file named ``test_visual_*.py`` runs with ``-m visual`` (Playwright); every other file runs with the default markers.
* Each file gets its own ``uv run pytest <file>`` process; a file that is still running after ``--deadline`` seconds (default 1800 =
  30 min) is stopped with its whole process tree (browsers and servers it started included) and counted as "deadline"; the loop
  then stops (round 1122g; ``--continue-after-deadline`` keeps going) and the files not run go to ``<tag>_remaining.txt``.
* Logs: ``test-artifacts/logs/<date>/<tag>_<file>.log``; the summary (rewritten after every file since round 1124 night, as is the list
  of files not run, so a run stopped from outside keeps both) (markdown table: passed / failed / skipped / errors / time /
  peak memory / status) is printed and written to ``<tag>_summary.md``; files not yet run (Ctrl+C, or a stop) are written to
  ``<tag>_remaining.txt``, which ``--from-file`` reads back.
* No browser or Panel server is started here: only pytest processes (rule 16 of GEMINI.md).
* psutil is optional (not a project dependency): without it the memory column says "n/a".
* 2026-12-01: the free system memory is logged before each visual file, and after EVERY file the test processes left behind
  (any process the file's pytest started that is still alive, found by pid; any Playwright Chromium / node driver or Panel / Bokeh
  server) are killed and listed in the "leftovers" column (needs psutil). A pytest started by hand next to the runner is never
  touched.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY_RE = re.compile(r"(\d+) (passed|failed|skipped|error|errors|deselected|xfailed|xpassed)")

try:  # optional: peak memory of the pytest process tree
    import psutil  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    psutil = None


def _tree_rss(pid: int) -> int:
    if psutil is None:
        return 0
    try:
        p = psutil.Process(pid)
        procs = [p, *p.children(recursive=True)]
    except psutil.Error:
        return 0
    total = 0
    for q in procs:
        try:
            total += q.memory_info().rss
        except psutil.Error:
            pass
    return total


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        proc.kill()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def _free_mb() -> int | None:
    """Free (available) system memory in MB, None without psutil."""
    if psutil is None:
        return None
    return int(psutil.virtual_memory().available // 2**20)


_BROWSER_NAMES = ("chrome", "chromium", "headless_shell", "chrome-headless-shell")


def _leftover_kind(info: dict[str, object]) -> str | None:
    """What a test process left behind by ANY run is (``chromium`` / ``playwright-driver`` / ``panel-server``), None otherwise.

    Only a path or command line naming Playwright or ``panel serve`` / ``bokeh serve`` matches: the user's own Chrome never does. A
    pytest is never matched by name (a run started by hand next to this one is not a leftover): the survivors of this runner's own
    file are found by their pids (``_descendants``)."""
    name = str(info.get("name") or "").lower().removesuffix(".exe")
    exe = str(info.get("exe") or "").lower()
    cmd = " ".join(str(c) for c in (info.get("cmdline") or [])).lower()  # type: ignore[union-attr]
    if name in _BROWSER_NAMES and ("ms-playwright" in exe or "playwright" in cmd):
        return "chromium"
    if name == "node" and "playwright" in cmd:
        return "playwright-driver"
    if "panel serve" in cmd or "bokeh serve" in cmd:
        return "panel-server"
    return None


def _descendants(pid: int) -> dict[int, float]:
    """``{pid: create_time}`` of the process tree under ``pid`` (empty without psutil)."""
    if psutil is None:
        return {}
    try:
        return {q.pid: q.create_time() for q in psutil.Process(pid).children(recursive=True)}
    except psutil.Error:
        return {}


def _kill_leftovers(started: dict[int, float] | None = None) -> list[str]:
    """Kill the test processes still alive after a file (2026-12-01): the processes this file started (``started``: pid →
    creation time, so a reused pid is never hit) and any Playwright browser / driver or Panel server; ``"<kind> <name> pid <n>"``
    for each one found."""
    if psutil is None:
        return []
    me = psutil.Process()
    mine = {me.pid, *(q.pid for q in me.parents())}
    started = started or {}
    found: list[str] = []
    for proc in psutil.process_iter(["pid", "name", "exe", "cmdline", "create_time"]):
        try:
            if proc.pid in mine:
                continue
            kind = _leftover_kind(proc.info)
            if kind is None and proc.pid in started and abs(float(proc.info.get("create_time") or 0) - started[proc.pid]) < 1e-3:
                kind = "child"
            if kind is None:
                continue
            found.append(f"{kind} {proc.info.get('name')} pid {proc.pid}")
            proc.kill()
        except psutil.Error:
            continue
    return found


def _counts(text: str) -> dict[str, int]:
    out = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    tail = "\n".join(text.splitlines()[-5:])  # the pytest summary line
    for n, word in SUMMARY_RE.findall(tail):
        key = "errors" if word.startswith("error") else word
        if key in out:
            out[key] = int(n)
    return out


def run_file(path: str, log: Path, deadline_s: float) -> dict[str, object]:
    """One file in its own pytest process; returns the row of the summary."""
    cmd = ["uv", "run", "pytest", path, "-q", "-p", "no:cacheprovider"]
    if Path(path).name.startswith("test_visual_"):
        cmd += ["-m", "visual"]
    t0 = time.monotonic()
    peak = 0
    status = "ok"
    started: dict[int, float] = {}  # every process this file's pytest started (checked again after it ends)
    with log.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"$ {' '.join(cmd)}\n")
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                peak = max(peak, _tree_rss(proc.pid))
                started.update(_descendants(proc.pid))
                if time.monotonic() - t0 > deadline_s:
                    status = "deadline"
                    _kill_tree(proc)
                    break
                time.sleep(1.0)
        except KeyboardInterrupt:
            _kill_tree(proc)
            raise
    elapsed = time.monotonic() - t0
    text = log.read_text(encoding="utf-8", errors="replace")
    row: dict[str, object] = {"file": Path(path).name, **_counts(text), "time": elapsed, "peak": peak, "status": status}
    row["started"] = started
    if status == "ok" and proc.returncode not in (0, None):
        row["status"] = f"exit {proc.returncode}"
    return row


def _table(rows: list[dict[str, object]]) -> str:
    head = (
        "| file | passed | failed | skipped | errors | time (s) | peak memory (MB) | free before (MB) | leftovers | status |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
    )
    body = "".join(
        f"| {r['file']} | {r['passed']} | {r['failed']} | {r['skipped']} | {r['errors']} | {float(r['time']):.1f} | "  # type: ignore[arg-type]
        f"{(int(r['peak']) // 2**20) if r['peak'] else 'n/a'} | "  # type: ignore[call-overload]
        f"{r.get('free_before') if r.get('free_before') is not None else ''} | "
        f"{'; '.join(r.get('leftovers') or [])} | {r['status']} |\n"  # type: ignore[arg-type]
        for r in rows
    )
    tot = {k: sum(int(r[k]) for r in rows) for k in ("passed", "failed", "skipped", "errors")}  # type: ignore[call-overload]
    return head + body + f"\n**{len(rows)} files: {tot['passed']} passed, {tot['failed']} failed, {tot['skipped']} skipped, {tot['errors']} errors.**\n"


def _write_progress(log_dir: Path, tag: str, rows: list[dict[str, object]], rest: list[str]) -> None:
    (log_dir / f"{tag}_summary.md").write_text(_table(rows), encoding="utf-8", newline="\n")
    remaining = log_dir / f"{tag}_remaining.txt"
    if rest:
        remaining.write_text("\n".join(rest) + "\n", encoding="utf-8", newline="\n")
    elif remaining.exists():
        remaining.unlink()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", help="test files (paths relative to the repository root)")
    ap.add_argument("--from-file", help="a text file with one test file per line (e.g. a <tag>_remaining.txt)")
    ap.add_argument("--deadline", type=float, default=1800.0, help="seconds per file (default 1800 = 30 min)")
    ap.add_argument("--tag", default="run", help="prefix of the log, summary and remaining files")
    ap.add_argument("--log-dir", help="default: test-artifacts/logs/<today>")
    ap.add_argument("--continue-after-deadline", action="store_true", help="do not stop the loop when a file hits its deadline")
    a = ap.parse_args(argv)
    files = list(a.files)
    if a.from_file:
        files += [ln.strip() for ln in Path(a.from_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not files:
        ap.error("give test files or --from-file")
    missing = [f for f in files if not (ROOT / f).is_file()]
    if missing:
        ap.error("not found: " + ", ".join(missing))
    log_dir = Path(a.log_dir) if a.log_dir else ROOT / "test-artifacts" / "logs" / _dt.datetime.now().astimezone().date().isoformat()
    log_dir.mkdir(parents=True, exist_ok=True)
    remaining_path = log_dir / f"{a.tag}_remaining.txt"
    rows: list[dict[str, object]] = []
    done = 0
    try:
        for f in files:
            log = log_dir / f"{a.tag}_{Path(f).stem}.log"
            visual = Path(f).name.startswith("test_visual_")
            free = _free_mb() if visual else None
            print(f"[{done + 1}/{len(files)}] {f} ..." + (f" (free memory {free} MB)" if free is not None else ""), flush=True)
            row = run_file(f, log, a.deadline)
            row["free_before"] = free
            row["leftovers"] = _kill_leftovers(row.pop("started", None))  # type: ignore[arg-type]  # after every file
            if row["leftovers"]:
                print(f"    LEFTOVER processes killed: {'; '.join(row['leftovers'])}", flush=True)  # type: ignore[arg-type]
            rows.append(row)
            done += 1
            peak = f"{int(row['peak']) // 2**20} MB" if row["peak"] else "n/a"  # type: ignore[call-overload]
            print(f"    {row['passed']} passed, {row['failed']} failed, {row['skipped']} skipped, {row['errors']} errors, "
                  f"{float(row['time']):.1f} s, peak {peak}, {row['status']}", flush=True)  # type: ignore[arg-type]  # fmt: skip
            # round 1124 night: the summary and the files not run yet are written after EVERY file, so a run stopped from outside
            # (the machine low on memory, a closed terminal) keeps its table and can be resumed with --from-file
            _write_progress(log_dir, a.tag, rows, files[done:])
            if row["status"] == "deadline" and not a.continue_after_deadline:
                print(f"{f} hit its deadline ({a.deadline:.0f} s): its process tree was stopped; the loop stops here.", flush=True)
                break
    except KeyboardInterrupt:
        print("Stopped by hand; the file running was not counted.", flush=True)
    rest = files[done:]
    if rest:
        remaining_path.write_text("\n".join(rest) + "\n", encoding="utf-8", newline="\n")
        print(f"{len(rest)} files not run: {remaining_path}")
    elif remaining_path.exists():
        remaining_path.unlink()  # this run's own list from an earlier, interrupted run: everything has now run
    table = _table(rows)
    (log_dir / f"{a.tag}_summary.md").write_text(table, encoding="utf-8", newline="\n")
    print(table)
    bad = any(int(r["failed"]) or int(r["errors"]) or r["status"] != "ok" for r in rows)  # type: ignore[call-overload]
    return 1 if bad or rest else 0


if __name__ == "__main__":
    sys.exit(main())
