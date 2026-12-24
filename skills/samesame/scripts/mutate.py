#!/usr/bin/env python3
"""Break the code on purpose, one small change at a time, and see whether the tests notice.

  mutate.py MUTATIONS.json [--timeout SECONDS] -- TEST COMMAND...
  mutate.py --restore

MUTATIONS.json is a list of {"name", "file", "find", "replace"}. Paths are relative
to the current directory. "find" must occur exactly once in the file.

Exit codes: 0 every mutation was caught, 1 at least one survived, 2 the run is not usable.

Each file is backed up inside the git directory before it is changed and put back
byte for byte afterwards, so uncommitted work is safe. If the process is killed outright,
the next run (or --restore) puts the file back first.
"""
from __future__ import annotations

import ast
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

stopped: int | None = None
child: subprocess.Popen | None = None


class Unusable(Exception):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kill_child() -> None:
    if child and child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def on_signal(signum: int, _frame: object) -> None:
    # Never raise here: an exception in the middle of a write is what loses files.
    global stopped
    stopped = signum
    kill_child()


def git_path(*args: str) -> Path:
    p = subprocess.run(["git", "rev-parse", *args], capture_output=True, text=True)
    if p.returncode:
        raise Unusable("run this inside a git repository")
    return Path(p.stdout.strip()).resolve()


def write(path: Path, data: bytes) -> None:
    """Write, and move the mtime to a later whole second.

    Python decides whether a .pyc is stale from the mtime in seconds plus the size, and
    build tools compare mtimes. Two same-size writes within a second would go unnoticed.
    """
    before = path.stat().st_mtime_ns // 10**9
    path.write_bytes(data)
    now = max(time.time_ns(), (before + 1) * 10**9)
    os.utime(path, ns=(now, now))


class Backup:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(exist_ok=True)
        self.note, self.copy = folder / "pending.json", folder / "original"
        self.lock = open(folder / "lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Unusable("another mutate.py is running in this repository") from None

    def save(self, path: Path, original: bytes, mutated: bytes) -> None:
        self.copy.write_bytes(original)
        draft = self.note.with_suffix(".tmp")
        draft.write_text(json.dumps({"file": str(path), "original": digest(original), "mutated": digest(mutated)}))
        os.replace(draft, self.note)

    def restore(self) -> str | None:
        """Put the original back. Returns the path, or None when nothing was pending."""
        if not self.note.exists():
            return None
        note = json.loads(self.note.read_text())
        path, original = Path(note["file"]), self.copy.read_bytes()
        now = digest(path.read_bytes()) if path.is_file() else "missing"
        if digest(original) != note["original"]:
            raise Unusable(f"the backup {self.copy} is damaged; check {path} by hand")
        if now not in (note["original"], note["mutated"]):
            raise Unusable(
                f"{path} was changed by something else while it was mutated, so it was left alone.\n"
                f"The original is in {self.copy}. Compare them, then delete {self.note}."
            )
        if now == note["mutated"]:
            write(path, original)
        self.note.unlink()
        self.copy.unlink()
        return str(path)


def run(command: list[str], timeout: float) -> int | None:
    """Exit code of the test command, or None when it timed out."""
    global child
    # A .pyc compiled from mutated source must not outlive the mutation.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        child = subprocess.Popen(command, env=env, start_new_session=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise Unusable(f"cannot run {command[0]}: {e.strerror}") from None
    if stopped:
        kill_child()
    try:
        return child.wait(timeout)
    except subprocess.TimeoutExpired:
        kill_child()
        child.wait()
        return None


def load(source: Path, root: Path) -> list[tuple[str, Path, bytes, bytes]]:
    """Check every mutation before running anything."""
    try:
        items = json.loads(source.read_text())
    except (OSError, ValueError) as e:
        raise Unusable(f"cannot read {source}: {e}") from None
    if not isinstance(items, list) or not items:
        raise Unusable(f"{source} must be a non-empty list")
    ready, problems = [], []
    for n, m in enumerate(items, 1):
        if not isinstance(m, dict) or not all(isinstance(m.get(k), str) for k in ("name", "file", "find", "replace")):
            problems.append(f"#{n}: needs name, file, find and replace, all strings")
            continue
        path = Path(m["file"]).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            problems.append(f"{m['name']}: {m['file']} is not a file in this repository")
            continue
        data, find, replace = path.read_bytes(), m["find"].encode(), m["replace"].encode()
        count = data.count(find) if find else 0
        if count != 1:
            problems.append(f"{m['name']}: 'find' occurs {count} times in {m['file']}, expected once")
        elif find == replace:
            problems.append(f"{m['name']}: 'find' and 'replace' are the same")
        else:
            mutated = data.replace(find, replace)
            if path.suffix == ".py":
                try:
                    ast.parse(mutated)
                except (SyntaxError, ValueError):
                    # Any test would "catch" a file that does not parse, which proves nothing.
                    problems.append(f"{m['name']}: the changed file is not valid Python")
                    continue
            ready.append((m["name"], path, data, mutated))
    if problems:
        raise Unusable("fix the mutation list first:\n  " + "\n  ".join(problems))
    return ready


def main(argv: list[str]) -> int:
    if argv in (["-h"], ["--help"]) or not argv:
        print(__doc__)
        return 0 if argv else 2
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, on_signal)
    root = git_path("--show-toplevel")
    backup = Backup(git_path("--absolute-git-dir") / "samesame")
    if found := backup.restore():
        print(f"Restored {found} from an interrupted run.")
    if argv == ["--restore"]:
        if not found:
            print("Nothing to restore.")
        return 0

    if "--" not in argv:
        raise Unusable("put the test command after --")
    cut = argv.index("--")
    options, command = argv[:cut], argv[cut + 1 :]
    timeout = 600.0
    if "--timeout" in options:
        at = options.index("--timeout")
        try:
            timeout = float(options[at + 1])
        except (IndexError, ValueError):
            raise Unusable("--timeout needs a number of seconds") from None
        del options[at : at + 2]
    if len(options) != 1 or not command:
        raise Unusable("usage: mutate.py MUTATIONS.json [--timeout SECONDS] -- TEST COMMAND...")
    mutations = load(Path(options[0]), root)

    code = run(command, timeout)
    if stopped:
        return 128 + stopped
    if code != 0:
        raise Unusable(f"the tests must pass before anything is broken ({'timed out' if code is None else f'exit {code}'})")

    rows, survived = [], 0
    for name, path, original, mutated in mutations:
        if path.read_bytes() != original:
            raise Unusable(f"{path} changed during the run")
        backup.save(path, original, mutated)
        write(path, mutated)
        try:
            code = 0 if stopped else run(command, timeout)
        finally:
            backup.restore()
        if stopped:
            print(f"Stopped by signal {stopped}. {path} is back to what it was.", file=sys.stderr)
            return 128 + stopped
        survived += code == 0
        outcome = "**survived**" if code == 0 else "caught (timed out)" if code is None else f"caught (exit {code})"
        rows.append(f"| {name} | {outcome} |")

    print("\n| What was broken | Tests |\n|---|---|")
    print("\n".join(rows))
    print(f"\n{len(rows) - survived} of {len(rows)} caught.")
    return 1 if survived else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Unusable as e:
        print(f"mutate.py: {e}", file=sys.stderr)
        sys.exit(2)
