#!/usr/bin/env python3
"""Tie each requested check to the working files it actually ran against.

Run from the git root:
  evidence.py init TASK 'first requirement' 'second requirement'
  evidence.py run TASK 1 -- COMMAND [ARGS...]
  evidence.py status TASK

Exit 0 if the requested operation passed, 1 for gaps or failures, 2 for usage/setup.
The command runs as you. Only run checks you trust. No shell is added.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def git(*args: str) -> bytes:
    result = subprocess.run(["git", *args], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def snapshot() -> str:
    """Hash working bytes, not the index. Staging or committing alone is harmless."""
    names = git("ls-files", "-z", "-co", "--exclude-standard").split(b"\0")
    total = hashlib.sha256()
    for name in sorted(set(names) - {b""}):
        path = Path(os.fsdecode(name))
        if path.is_symlink():
            kind, digest = b"L", hashlib.sha256(os.readlink(name))
        elif path.is_file():
            kind = b"X" if path.stat().st_mode & 0o111 else b"F"
            digest = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
        elif not path.exists():
            continue
        else:
            raise ValueError(f"cannot snapshot {path} (submodule or special file)")
        total.update(name + b"\0" + kind + digest.digest())
    return total.hexdigest()


def save(path: Path, rows: list[dict]) -> None:
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    draft.replace(path)


def execute(args: argparse.Namespace, path: Path, lock_fd: int) -> int:
    if args.action == "init":
        if path.exists():
            raise ValueError("task already exists. Choose another name or reuse its checks.")
        if any(not label.strip() for label in args.labels):
            raise ValueError("give each requirement a name")
        save(path, [{"label": label} for label in args.labels])
    if not path.exists():
        raise ValueError("unknown task. Run init first.")
    rows = json.loads(path.read_text())
    if args.action == "run":
        if not 1 <= args.index <= len(rows) or not args.command:
            raise ValueError("choose an existing requirement number and supply a command after --")
        row = rows[args.index - 1]
        # Invalidate old evidence before launch. Interruptions must not resurrect a pass.
        row.update(state="unfinished", program=Path(args.command[0]).name)
        row.pop("snapshot", None)
        save(path, rows)
        before = snapshot()
        # If the wrapper is killed, the foreground checker can outlive it.
        # Let that process keep the task locked until it closes the descriptor.
        code = subprocess.run(args.command, pass_fds=(lock_fd,)).returncode
        if code:
            row["state"] = f"failed (exit {code})"
        elif before != snapshot():
            row["state"] = "changed during check"
        else:
            row.update(state="passed", snapshot=before)
        save(path, rows)
        print(f"{args.index}. {row['label']} — {row['state']}", file=sys.stderr)
        return int(row["state"] != "passed")

    current = snapshot() if args.action == "status" else None
    gaps = 0
    for number, row in enumerate(rows, 1):
        state = row.get("state", "not run")
        if state == "passed" and row.get("snapshot") != current:
            state = "stale"
        gaps += state != "passed"
        print(f"{number}. {row['label']} — {state}")
    if args.action == "init":
        return 0
    print(f"{len(rows) - gaps}/{len(rows)} checks passed on these files. Review what each check covers.")
    return int(bool(gaps))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "run", "status"):
        cmd = sub.add_parser(action)
        cmd.add_argument("task")
        if action == "init":
            cmd.add_argument("labels", nargs="+")
        if action == "run":
            cmd.add_argument("index", type=int)
            cmd.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.task):
        raise ValueError("use a simple task name with letters, digits, - or _")
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the git root")
    folder = Path(os.fsdecode(git("rev-parse", "--absolute-git-dir").rstrip(b"\n"))) / "notdone"
    folder.mkdir(exist_ok=True)
    with (folder / (args.task + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("a check for this task is still running") from None
        return execute(args, folder / (args.task + ".json"), lock.fileno())


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as exc:
        print(f"evidence.py: {exc}", file=sys.stderr)
        sys.exit(2)
