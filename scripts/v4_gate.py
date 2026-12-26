#!/usr/bin/env python3
"""V4 final gate: run every verification command, record real results, and
derive the verdict mechanically.

Nothing in the ledger is typed by hand: exit codes, durations, pytest counts and
output tails are captured from the commands themselves, and the verdict is
computed from the exit codes. This is what "numbers from output" means.

Because the full gate can exceed an agent shell's 120s limit, run it detached:

    python scripts/bg_run.py start gate -- python scripts/v4_gate.py
    python scripts/bg_run.py wait gate

Options:
    --only NAME            run just one gate (repeatable)
    --blocked-ok NAME      accept NAME failing as an explicitly BLOCKED item
                           (repeatable). The verdict then becomes
                           "V4 COMPLETE WITH BLOCKED ITEMS: ...". Only use this
                           when the failure is genuinely outside this branch's
                           control, and say why in docs/v4-report.md.
    --out PATH             ledger path (default docs/v4-gate-ledger.md)
    --timeout SECONDS      per-gate timeout (default 1800)

Edit the GATES list below ONCE, using the real scripts that exist in this repo
(import-rules checker, leak check, verify_all, ...). A gate whose command cannot
be started is recorded as a failure, never skipped.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


@dataclass(frozen=True)
class Gate:
    name: str
    command: tuple[str, ...]
    purpose: str
    allow_empty: bool = False  # pytest exit code 5 (no tests selected) counts as pass


# ---- EDIT THIS LIST to match the repository --------------------------------
GATES: tuple[Gate, ...] = (
    Gate(
        "pytest-fast",
        (PY, "-m", "pytest", "-q", "-m", "not slow", "-p", "no:cacheprovider"),
        "all non-slow tests, including the mandatory 8d/8e/8h/8k",
    ),
    Gate(
        "pytest-slow",
        (PY, "-m", "pytest", "-q", "-m", "slow", "-p", "no:cacheprovider"),
        "slow tests (end-to-end seeded repo); may select 0 tests",
        allow_empty=True,
    ),
    Gate("ruff", (PY, "-m", "ruff", "check", "."), "lint is clean"),
    # Replace/extend with the real project scripts, for example:
    # Gate("import-rules", (PY, "scripts/check_import_rules.py"), "module isolation (I4)"),
    # Gate("leak-check", (PY, "scripts/check_no_secrets_in_artifacts.py"), "no secret values (I1, I6)"),
    # Gate("verify-all", (PY, "scripts/verify_all.py"), "repo-wide verification"),
)
# ----------------------------------------------------------------------------

_COUNT_RE = re.compile(
    r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed|deselected|warnings?)"
)


@dataclass
class Result:
    gate: Gate
    exit_code: int
    seconds: float
    tail: str
    counts: dict[str, int] = field(default_factory=dict)
    note: str = ""

    @property
    def ok(self) -> bool:
        if self.exit_code == 0:
            return True
        return self.gate.allow_empty and self.exit_code == 5


def run_gate(gate: Gate, timeout: int) -> Result:
    started = time.monotonic()
    note = ""
    try:
        proc = subprocess.run(
            list(gate.command),
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
        code = proc.returncode
        output = proc.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        code = 124
        output = (exc.stdout or b"").decode("utf-8", "replace") if exc.stdout else ""
        note = f"TIMEOUT after {timeout}s"
    except OSError as exc:
        code = 127
        output = ""
        note = f"could not start: {exc}"
    seconds = time.monotonic() - started
    lines = output.splitlines()
    tail = "\n".join(lines[-15:])
    counts: dict[str, int] = {}
    for match in _COUNT_RE.finditer("\n".join(lines[-5:])):
        key = match.group(2).rstrip("s") if match.group(2).startswith("error") else match.group(2)
        counts[key] = int(match.group(1))
    return Result(gate, code, seconds, tail, counts, note)


def verdict(results: list[Result], blocked_ok: set[str]) -> tuple[str, list[str]]:
    failed = [r for r in results if not r.ok]
    unaccepted = [r for r in failed if r.gate.name not in blocked_ok]
    if unaccepted:
        return "V4 INCOMPLETE", [r.gate.name for r in unaccepted]
    if failed:
        return "V4 COMPLETE WITH BLOCKED ITEMS", [r.gate.name for r in failed]
    return "V4 COMPLETE", []


def render(results: list[Result], blocked_ok: set[str], partial: bool = False) -> str:
    final, names = verdict(results, blocked_ok)
    if partial:
        final = "NOT A FINAL VERDICT (partial run via --only; would be: " + final + ")"
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    try:
        sha = (
            subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(ROOT),
                capture_output=True,
                check=False,
                timeout=30,
            )
            .stdout.decode()
            .strip()
            or "unknown"
        )
    except (OSError, subprocess.TimeoutExpired):
        sha = "unknown"
    out = [
        "# V4 Gate Ledger",
        "",
        f"Generated: {now}  |  commit: {sha}  |  generated by scripts/v4_gate.py "
        "(all values below were captured from the commands, none typed by hand)",
        "",
        "| Gate | Result | Exit | Seconds | Counts |",
        "|------|--------|------|---------|--------|",
    ]
    for r in results:
        status = "PASS" if r.ok else ("BLOCKED (accepted)" if r.gate.name in blocked_ok else "FAIL")
        counts = ", ".join(f"{v} {k}" for k, v in r.counts.items()) or "-"
        out.append(f"| {r.gate.name} | {status} | {r.exit_code} | {r.seconds:.1f} | {counts} |")
    out += ["", "## Evidence (last 15 output lines of each gate)", ""]
    for r in results:
        out += [
            f"### {r.gate.name} - {r.gate.purpose}",
            "",
            f"Command: `{subprocess.list2cmdline(list(r.gate.command))}`",
        ]
        if r.note:
            out.append(f"Note: {r.note}")
        out += ["", "```", r.tail or "(no output)", "```", ""]
    out += ["## Verdict", "", f"**{final}**" + (f": {', '.join(names)}" if names else ""), ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--blocked-ok", action="append", default=[])
    parser.add_argument("--out", default="docs/v4-gate-ledger.md")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args(argv)

    names = {g.name for g in GATES}
    for requested in args.only + args.blocked_ok:
        if requested not in names:
            parser.error(f"unknown gate {requested!r}; known: {sorted(names)}")
    selected = [g for g in GATES if not args.only or g.name in args.only]

    results: list[Result] = []
    for gate in selected:
        print(f"[gate] running {gate.name} ...", flush=True)
        result = run_gate(gate, args.timeout)
        print(
            f"[gate] {gate.name}: exit={result.exit_code} in {result.seconds:.1f}s "
            f"{result.counts or ''} {result.note}",
            flush=True,
        )
        results.append(result)

    blocked_ok = set(args.blocked_ok)
    partial = bool(args.only)
    text = render(results, blocked_ok, partial)
    out_path = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    final, names_list = verdict(results, blocked_ok)
    print(f"[gate] ledger written to {out_path}")
    label = "PARTIAL RUN (not final), would be: " if partial else "VERDICT: "
    print(f"[gate] {label}{final}" + (f": {', '.join(names_list)}" if names_list else ""))
    return 0 if final == "V4 COMPLETE" and not partial else 1


if __name__ == "__main__":
    sys.exit(main())
