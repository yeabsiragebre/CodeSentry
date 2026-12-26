"""Command runner with memory: never re-runs the same command on unchanged code.

Usage (from the project root):
  python scripts/tr.py -- python -m pytest tests/test_x.py -q
  python scripts/tr.py --bg -- python -m pytest -q     long runs: starts detached, returns at once
  python scripts/tr.py --wait KEY8 [--max-seconds 90]   wait for a background run (max 40 polls per key)
  python scripts/tr.py --ledger                         last results; * marks results for the CURRENT code
Only commands that start with "python" are allowed. Results are cached by (code digest, exact command).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP_DIRS = ("app", "tests", "scripts")
EXTRA_FILES = ("pyproject.toml", "data/seeded/manifest.json")
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv"}
MAX_POLLS = 40


def tree_digest(root: Path = ROOT) -> str:
    rels: set[Path] = set()
    for top in TOP_DIRS:
        base = root / top
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            rel = path.relative_to(root)
            if path.is_file() and path.suffix != ".pyc" and not (set(rel.parts) & SKIP_PARTS):
                rels.add(rel)
    for extra in EXTRA_FILES:
        if (root / extra).is_file():
            rels.add(Path(extra))
    digest = hashlib.sha256()
    for rel in sorted(rels, key=lambda r: r.as_posix()):
        digest.update(rel.as_posix().encode("utf-8") + b"\0")
        digest.update((root / rel).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def make_key(digest: str, cmd: list[str]) -> str:
    return hashlib.sha256((digest + "\0" + " ".join(cmd)).encode("utf-8")).hexdigest()


def read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def find_entry(path: Path, prefix: str) -> dict | None:
    for entry in reversed(read_ledger(path)):
        if str(entry.get("key", "")).startswith(prefix):
            return entry
    return None


def summarize(text: str) -> tuple[str, list[str]]:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    summary = lines[-1] if lines else "(no output)"
    for ln in reversed(lines):
        if " in " in ln and re.search(r"\b(passed|failed|errors?|skipped|deselected)\b", ln):
            summary = ln.strip("= ").strip()
            break
    failed = [ln[:300] for ln in lines if ln.startswith(("FAILED", "ERROR "))][:10]
    return summary[:300], failed


def run_subprocess(cmd: list[str], root: Path) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, *cmd[1:]],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def execute(cmd, *, root=ROOT, runner=run_subprocess, digest=None, key=None):
    ledger = root / "data" / "tr_ledger.jsonl"
    logs = root / "data" / "tr_logs"
    digest = digest or tree_digest(root)
    key = key or make_key(digest, cmd)
    hit = find_entry(ledger, key)
    if hit is not None:
        return hit, True
    logs.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    code, text = runner(cmd, root)
    log = logs / f"{key[:8]}.txt"
    log.write_text(text, encoding="utf-8")
    summary, failed = summarize(text)
    entry = {
        "key": key,
        "digest": digest[:12],
        "cmd": " ".join(cmd),
        "exit": code,
        "summary": summary,
        "failed": failed,
        "seconds": round(time.monotonic() - started, 1),
        "log": log.relative_to(root).as_posix(),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry, False


def show(entry: dict, label: str) -> None:
    print(f"{label}: {entry['cmd']}")
    print(f"exit={entry['exit']} seconds={entry['seconds']} | {entry['summary']}")
    for line in entry["failed"]:
        print("  " + line)
    if label.startswith("CACHED") and entry["exit"] != 0:
        print(
            "SAME FAILURE ON UNCHANGED CODE: change the code or the test before running this again."
        )
    print(f"full log: {entry['log']}   key: {entry['key'][:8]}")


def show_ledger(root: Path = ROOT, last: int = 15) -> None:
    current = tree_digest(root)[:12]
    entries = read_ledger(root / "data" / "tr_ledger.jsonl")[-last:]
    if not entries:
        print("ledger empty")
    for e in entries:
        mark = "*" if e.get("digest") == current else " "
        print(
            f"{mark} {e.get('at', '')} {str(e.get('key', ''))[:8]} exit={e.get('exit')} "
            f"{str(e.get('cmd', ''))[:80]} | {str(e.get('summary', ''))[:60]}"
        )
    print("* = result is for the CURRENT code")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def lock_file(root: Path, key: str) -> Path:
    return root / "data" / "tr_logs" / f"{key[:8]}.lock"


def read_pid(lock: Path) -> int:
    try:
        return int(lock.read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return 0


def start_bg(cmd: list[str], key: str, digest: str, root: Path = ROOT) -> int:
    (root / "data" / "tr_logs").mkdir(parents=True, exist_ok=True)
    lock = lock_file(root, key)
    if lock.exists() and pid_alive(read_pid(lock)):
        print(
            f"ALREADY RUNNING key={key[:8]}: do not start another. Use: python scripts/tr.py --wait {key[:8]}"
        )
        return 0
    lock.unlink(missing_ok=True)
    args = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        "--key",
        key,
        "--digest",
        digest,
        "--",
        *cmd,
    ]
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0
    proc = subprocess.Popen(
        args,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    lock.write_text(f"{proc.pid} {time.time()}", encoding="utf-8")
    print(f"STARTED key={key[:8]} pid={proc.pid}. Next: python scripts/tr.py --wait {key[:8]}")
    return 0


def wait(prefix: str, max_seconds: int, root: Path = ROOT, sleep=time.sleep) -> int:
    ledger = root / "data" / "tr_ledger.jsonl"
    logs = root / "data" / "tr_logs"
    logs.mkdir(parents=True, exist_ok=True)
    polls_file = logs / f"{prefix[:8]}.polls"
    try:
        polls = int(polls_file.read_text(encoding="utf-8")) + 1
    except (OSError, ValueError):
        polls = 1
    polls_file.write_text(str(polls), encoding="utf-8")
    if polls > MAX_POLLS:
        print(
            f"TOO MANY POLLS ({MAX_POLLS}). OWNER ACTION: run the same command in your own terminal, then continue."
        )
        return 3
    deadline = time.monotonic() + max_seconds
    while True:
        entry = find_entry(ledger, prefix)
        if entry is not None:
            show(entry, "DONE")
            return int(entry["exit"])
        locks = list(logs.glob(f"{prefix[:8]}*.lock"))
        if not locks:
            print("NOT FOUND: no result and no running job for this key. Start it with --bg.")
            return 4
        if not pid_alive(read_pid(locks[0])):
            print(
                "BACKGROUND RUN DIED WITHOUT A RESULT (see data/tr_logs). Count this as one failed attempt."
            )
            return 1
        if time.monotonic() >= deadline:
            print(f"RUNNING (poll {polls}/{MAX_POLLS}). Call --wait again.")
            return 0
        sleep(3)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:
        split = argv.index("--")
        opts, cmd = argv[:split], argv[split + 1 :]
    else:
        opts, cmd = argv, []
    ap = argparse.ArgumentParser(prog="tr.py")
    ap.add_argument("--bg", action="store_true")
    ap.add_argument("--wait", metavar="KEY8")
    ap.add_argument("--max-seconds", type=int, default=90)
    ap.add_argument("--ledger", action="store_true")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--key")
    ap.add_argument("--digest")
    ns = ap.parse_args(opts)
    if ns.ledger:
        show_ledger()
        return 0
    if ns.wait:
        return wait(ns.wait, ns.max_seconds)
    if not cmd or cmd[0] != "python":
        print(
            'usage: python scripts/tr.py [--bg] -- python <args>   (only "python" commands are allowed)'
        )
        return 2
    if ns.child:
        try:
            execute(cmd, digest=ns.digest, key=ns.key)
        finally:
            if ns.key:
                lock_file(ROOT, ns.key).unlink(missing_ok=True)
        return 0
    digest = tree_digest()
    key = make_key(digest, cmd)
    hit = find_entry(ROOT / "data" / "tr_ledger.jsonl", key)
    if hit is not None:
        show(hit, "CACHED - same code and same command, NOT rerun")
        return int(hit["exit"])
    if ns.bg:
        return start_bg(cmd, key, digest)
    entry, _ = execute(cmd, digest=digest, key=key)
    show(entry, "RAN")
    return int(entry["exit"])


if __name__ == "__main__":
    sys.exit(main())
