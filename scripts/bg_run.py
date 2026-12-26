#!/usr/bin/env python3
"""Run a long command in the background and poll it.

Agent shells often kill any command that runs longer than ~120s. This runner
starts the command fully detached, logs all output to a file, records the exit
code, and lets you poll with short commands that always return quickly.

Usage (from the repo root; works on Windows, macOS and Linux):

    python scripts/bg_run.py start full -- python -m pytest -q -m "not slow"
    python scripts/bg_run.py wait  full              # waits up to 90s, prints tail
    python scripts/bg_run.py status full --tail 40   # instant
    python scripts/bg_run.py list

Files are written to .pytest_bg/<name>.{log,meta,exit} (add .pytest_bg/ to
.gitignore). Starting a name again replaces its previous files; refuses if that
name is still running.

Exit codes of this script:
    start  -> 0 started, 2 error/already running
    status -> 0 finished with exit 0, 1 finished non-zero or died,
              3 still running
    wait   -> same as status
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / ".pytest_bg"
DEFAULT_WAIT_S = 90
DEFAULT_TAIL = 25


def _files(name: str) -> dict[str, Path]:
    if not name or any(c in name for c in '/\\:*?"<>| '):
        raise SystemExit(f"bad run name {name!r} (use letters, digits, - and _)")
    return {kind: OUT_DIR / f"{name}.{kind}" for kind in ("log", "meta", "exit")}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # NOTE: never use os.kill(pid, 0) on Windows; it terminates the process.
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _tail(path: Path, lines: int) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 256 * 1024))
            data = fh.read()
    except OSError:
        return "(no log yet)"
    return "\n".join(data.decode("utf-8", "replace").splitlines()[-lines:])


def _state(name: str) -> tuple[str, int | None, dict]:
    """Return (state, exit_code, meta) where state is RUNNING|FINISHED|DIED|UNKNOWN."""
    files = _files(name)
    meta = _read_json(files["meta"])
    if meta is None:
        return "UNKNOWN", None, {}
    done = _read_json(files["exit"])
    if done is not None:
        return "FINISHED", int(done["exit_code"]), {**meta, **done}
    if _pid_alive(int(meta.get("pid", 0))):
        return "RUNNING", None, meta
    # Runner is gone but wrote no exit record (killed). Re-check once to avoid a
    # race with the runner writing its exit file just before it exits.
    time.sleep(0.5)
    done = _read_json(files["exit"])
    if done is not None:
        return "FINISHED", int(done["exit_code"]), {**meta, **done}
    return "DIED", None, meta


def _report(name: str, tail: int) -> int:
    files = _files(name)
    state, code, meta = _state(name)
    if state == "UNKNOWN":
        print(f"[{name}] no such run (looked in {OUT_DIR})")
        return 1
    now = time.time()
    started = float(meta.get("started", now))
    if state == "RUNNING":
        print(f"[{name}] RUNNING for {now - started:.0f}s  cmd: {meta.get('cmd')}")
    elif state == "FINISHED":
        took = float(meta.get("finished", now)) - started
        print(f"[{name}] FINISHED exit={code} in {took:.0f}s  cmd: {meta.get('cmd')}")
    else:
        print(f"[{name}] DIED without an exit record (killed?)  cmd: {meta.get('cmd')}")
    print(f"--- last {tail} log lines ({files['log']}) ---")
    print(_tail(files["log"], tail))
    if state == "RUNNING":
        return 3
    return 0 if code == 0 else 1


def cmd_start(args: argparse.Namespace) -> int:
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("start needs a command after the name, e.g. -- python -m pytest -q")
        return 2
    files = _files(args.name)
    OUT_DIR.mkdir(exist_ok=True)
    state, _, _ = _state(args.name)
    if state == "RUNNING":
        print(f"[{args.name}] is still running; wait for it or pick another name")
        return 2
    for path in files.values():
        path.unlink(missing_ok=True)

    popen_kwargs: dict = {}
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        popen_kwargs["creationflags"] = flags
    else:
        popen_kwargs["start_new_session"] = True

    runner = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_run", args.name, "--", *command],
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **popen_kwargs,
    )
    meta = {"pid": runner.pid, "started": time.time(), "cmd": subprocess.list2cmdline(command)}
    files["meta"].write_text(json.dumps(meta), encoding="utf-8")
    print(
        f"[{args.name}] started (runner pid {runner.pid}). Poll with: "
        f"python scripts/bg_run.py wait {args.name}"
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Internal: executed by the detached runner process."""
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    files = _files(args.name)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    exit_code = -1
    try:
        with files["log"].open("wb") as log:
            try:
                proc = subprocess.run(
                    command,
                    cwd=str(ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    check=False,
                )
                exit_code = proc.returncode
            except FileNotFoundError as exc:
                log.write(f"bg_run: command not found: {exc}\n".encode())
                exit_code = 127
            except Exception as exc:  # noqa: BLE001 - record any runner failure
                log.write(f"bg_run: runner error: {exc!r}\n".encode())
                exit_code = -1
    finally:
        tmp = files["exit"].with_suffix(".exit.tmp")
        tmp.write_text(
            json.dumps({"exit_code": exit_code, "finished": time.time()}), encoding="utf-8"
        )
        os.replace(tmp, files["exit"])
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    return _report(args.name, args.tail)


def cmd_wait(args: argparse.Namespace) -> int:
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        state, _, _ = _state(args.name)
        if state != "RUNNING":
            break
        time.sleep(1.0)
    return _report(args.name, args.tail)


def cmd_list(_: argparse.Namespace) -> int:
    if not OUT_DIR.exists():
        print("(no runs)")
        return 0
    for meta_path in sorted(OUT_DIR.glob("*.meta")):
        name = meta_path.name[: -len(".meta")]
        state, code, meta = _state(name)
        extra = f" exit={code}" if code is not None else ""
        print(f"{name}: {state}{extra}  {meta.get('cmd', '')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)

    p_start = sub.add_parser("start", help="start a command in the background")
    p_start.add_argument("name")
    p_start.add_argument("command", nargs=argparse.REMAINDER)
    p_start.set_defaults(func=cmd_start)

    p_run = sub.add_parser("_run")
    p_run.add_argument("name")
    p_run.add_argument("command", nargs=argparse.REMAINDER)
    p_run.set_defaults(func=cmd_run)

    p_status = sub.add_parser("status", help="show state and log tail (instant)")
    p_status.add_argument("name")
    p_status.add_argument("--tail", type=int, default=DEFAULT_TAIL)
    p_status.set_defaults(func=cmd_status)

    p_wait = sub.add_parser("wait", help="wait (bounded) for completion, then show tail")
    p_wait.add_argument("name")
    p_wait.add_argument("--timeout", type=int, default=DEFAULT_WAIT_S)
    p_wait.add_argument("--tail", type=int, default=DEFAULT_TAIL)
    p_wait.set_defaults(func=cmd_wait)

    p_list = sub.add_parser("list", help="list known runs")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
