#!/usr/bin/env python3
"""Tie each requested check to the working files it actually ran against.

Run from the git root:
  evidence.py list
  evidence.py init TASK 'first requirement' 'second requirement'
  evidence.py run TASK 1 -- COMMAND [ARGS...]
  evidence.py status TASK [--staged | --commit REV]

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
    # The index still lists former files replaced by directories and descendants
    # of directories replaced by symlinks. Let Git identify those obsolete paths.
    deleted = git("diff-files", "--no-renames", "--name-only", "--diff-filter=D", "-z").split(b"\0")
    total = hashlib.sha256()
    for name in sorted(set(names).difference(deleted, {b""})):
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


def git_snapshot(commit: str | None) -> str:
    """Match stored Git blobs to the working-file digest without a checkout."""
    if commit is not None:
        oid = git("rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}").decode().strip()
        entries = git("ls-tree", "-rz", oid)
        print(f"Checking committed files at {oid}")
    else:
        entries = git("ls-files", "--stage", "-z")
        # git add -N advertises an empty blob that a commit would not include.
        diff = ("diff", "--cached", "--no-renames", "--no-ext-diff", "--name-only", "-z")
        intent = set(git(*diff, "--ita-visible-in-index").split(b"\0"))
        intent.difference_update(git(*diff, "--ita-invisible-in-index").split(b"\0"))
        print("Checking staged files")
    blobs = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.split(b"\t", 1)
        mode, second, third = metadata.split()
        if commit is None:
            if third != b"0":
                raise ValueError("resolve index conflicts before checking staged files")
            if name in intent:
                continue
        kind = {b"100644": b"F", b"100755": b"X", b"120000": b"L"}.get(mode)
        if not kind:
            raise ValueError(f"unsupported Git entry: {os.fsdecode(name)}")
        blobs[name] = (kind, third if commit is not None else second)

    total = hashlib.sha256()
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        for name, (kind, blob) in sorted(blobs.items()):
            proc.stdin.write(blob + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3 or header[:2] != [blob, b"blob"]:
                raise ValueError(f"cannot read Git blob for {os.fsdecode(name)}")
            remaining = int(header[2])
            digest = hashlib.sha256()
            while remaining:
                chunk = proc.stdout.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("truncated Git blob")
                digest.update(chunk)
                remaining -= len(chunk)
            if proc.stdout.read(1) != b"\n":
                raise ValueError("invalid Git blob terminator")
            total.update(name + b"\0" + kind + digest.digest())
    if proc.returncode:
        raise ValueError("git cat-file did not finish successfully")
    return total.hexdigest()


def save(path: Path, rows: list[dict]) -> None:
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    draft.replace(path)


def read_rows(path: Path) -> list[dict]:
    rows = json.loads(path.read_text())
    if not isinstance(rows, list) or not rows or any(
        not isinstance(row, dict) or not isinstance(row.get("label"), str)
        or not row["label"].strip() or not isinstance(row.get("state", ""), str)
        for row in rows
    ):
        raise ValueError(f"invalid task record in {path.name}")
    return rows


def state_for(row: dict, current: str | None) -> str:
    state = row.get("state", "not run")
    if state == "passed" and (not current or row.get("snapshot") != current):
        return "stale"
    return state


def list_tasks(folder: Path) -> int:
    paths = sorted(folder.glob("*.json"))
    if not paths:
        print("No tasks in this worktree. Use init to start one.")
        return 0
    current = None
    errors = False
    for path in paths:
        try:
            with path.with_suffix(".lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    print(f"{path.stem} — busy")
                    continue
                rows = read_rows(path)
        except (OSError, ValueError) as exc:
            print(f"{path.stem} — cannot read task: {exc}", file=sys.stderr)
            errors = True
            continue
        if current is None and any(row.get("state") == "passed" for row in rows):
            current = snapshot()
        states = [state_for(row, current) for row in rows]
        gaps = [f"{i} {state}" for i, state in enumerate(states, 1) if state != "passed"]
        detail = " · " + ", ".join(gaps) if gaps else ""
        print(f"{path.stem} — {states.count('passed')}/{len(rows)} passed{detail}")
    return 2 if errors else 0


def execute(args: argparse.Namespace, path: Path, lock_fd: int) -> int:
    if args.action == "init":
        if path.exists():
            raise ValueError("task already exists. Choose another name or reuse its checks.")
        if any(not label.strip() for label in args.labels):
            raise ValueError("give each requirement a name")
        save(path, [{"label": label} for label in args.labels])
    if not path.exists():
        raise ValueError("unknown task. Run init first.")
    rows = read_rows(path)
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

    current = None
    if args.action == "status":
        current = git_snapshot(args.commit) if args.staged or args.commit is not None else snapshot()
    gaps = 0
    for number, row in enumerate(rows, 1):
        state = state_for(row, current)
        gaps += state != "passed"
        print(f"{number}. {row['label']} — {state}")
    if args.action == "init":
        return 0
    print(f"{len(rows) - gaps}/{len(rows)} checks passed on these files. Review what each check covers.")
    return int(bool(gaps))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="find tasks and gaps in this worktree")
    for action in ("init", "run", "status"):
        cmd = sub.add_parser(action)
        cmd.add_argument("task")
        if action == "status":
            target = cmd.add_mutually_exclusive_group()
            target.add_argument("--staged", action="store_true", help="compare with the full Git index")
            target.add_argument("--commit", metavar="REV", help="compare with a committed tree, e.g. HEAD")
        if action == "init":
            cmd.add_argument("labels", nargs="+")
        if action == "run":
            cmd.add_argument("index", type=int)
            cmd.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action != "list" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.task):
        raise ValueError("use a simple task name with letters, digits, - or _")
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the git root")
    folder = Path(os.fsdecode(git("rev-parse", "--absolute-git-dir").rstrip(b"\n"))) / "notdone"
    folder.mkdir(exist_ok=True)
    if args.action == "list":
        return list_tasks(folder)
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
