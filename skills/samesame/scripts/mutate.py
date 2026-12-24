#!/usr/bin/env python3
"""Break the code on purpose, one small change at a time, and see whether the tests notice.

  mutate.py MUTATIONS.json [--only TEXT] [--timeout SECONDS] [--strict] [--json] -- TEST COMMAND...
  mutate.py --compare BEFORE.json AFTER.json
  mutate.py --restore

MUTATIONS.json is a list of {"name", "file", "find", "replace"}. Paths are relative
to the current directory. "find" must occur exactly once in the file.

--compare checks two reports offline. Exit 1 for lost detections, 2 for incomplete evidence.
--only selects mutations containing TEXT in their name (case insensitive).
--strict counts only test exit 1 as caught. Other failures are inconclusive (exit 2).
--json prints a completed report on stdout and routes test output to stderr.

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
import math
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

    def restore(self) -> tuple[Path, bool] | None:
        """Put the original back. Return the path and whether the mutation was still present."""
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
        return path, now == note["mutated"]


def run(command: list[str], timeout: float, report_json: bool) -> int | None:
    """Exit code of the test command, or None when it timed out."""
    global child
    # A .pyc compiled from mutated source must not outlive the mutation.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        child = subprocess.Popen(command, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=sys.stderr if report_json else None)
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


def load(source: Path, root: Path, only: str | None) -> list[tuple[str, Path, bytes, bytes]]:
    """Check every mutation before running anything."""
    try:
        items = json.loads(source.read_text())
    except (OSError, ValueError) as e:
        raise Unusable(f"cannot read {source}: {e}") from None
    if not isinstance(items, list) or not items:
        raise Unusable(f"{source} must be a non-empty list")
    ready, problems = [], []
    seen = {}
    for n, m in enumerate(items, 1):
        if not isinstance(m, dict) or not all(isinstance(m.get(k), str) for k in ("name", "file", "find", "replace")):
            problems.append(f"#{n}: needs name, file, find and replace, all strings")
            continue
        if only and only.casefold() not in m["name"].casefold():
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
            key = (path, digest(mutated))
            if key in seen:
                print(f"Skipping {m['name']!r}: same change as {seen[key]!r} in {path}", file=sys.stderr)
                continue
            seen[key] = m["name"]
            ready.append((m["name"], path, data, mutated))
    if problems:
        raise Unusable("fix the mutation list first:\n  " + "\n  ".join(problems))
    if not ready:
        raise Unusable(f"no mutation names contain {only!r}")
    return ready


def classify(code: int | None, strict: bool, reset: bool = False) -> str:
    if reset:
        return "inconclusive"
    if code == 0:
        return "survived"
    if strict and code != 1:
        return "inconclusive"
    return "caught"


def compare(before: Path, after: Path) -> int:
    """Compare the same changes under the same test command without touching the project."""
    def read(path: Path) -> tuple[str, dict]:
        try:
            data = json.loads(path.read_text())
            if not data["results"] or not isinstance(data["command_id"], str):
                raise ValueError("missing run metadata")
            if type(data["strict"]) is not bool:
                raise ValueError("invalid strict flag")
            indexed, changes = {}, set()
            counts = {"caught": 0, "survived": 0, "inconclusive": 0}
            for row in data["results"]:
                key = (row["file"], row["name"], row["change_id"])
                change = (row["file"], row["change_id"])
                if change in changes:
                    raise ValueError(f"duplicate mutation: {row['name']}")
                changes.add(change)
                code = row["returncode"]
                if code is not None and type(code) is not int:
                    raise ValueError("invalid returncode")
                reset = row.get("reset", False)
                if type(reset) is not bool:
                    raise ValueError("invalid reset flag")
                outcome = classify(code, data["strict"], reset)
                if row["outcome"] != outcome:
                    raise ValueError(f"outcome disagrees with returncode for {row['name']}")
                counts[outcome] += 1
                # Re-evaluate compatibility reports too. A runner error is not a gain.
                indexed[key] = classify(code, strict=True, reset=reset)
            if data["counts"] != counts or any(type(n) is not int for n in data["counts"].values()):
                raise ValueError("counts disagree with results")
            return data["command_id"], indexed
        except (KeyError, OSError, ValueError, TypeError) as e:
            raise Unusable(f"cannot compare {path}: {e}. Regenerate both reports with --json.") from None

    command, old = read(before)
    other, new = read(after)
    if command != other:
        raise Unusable("use the same test command for both runs")
    if old.keys() != new.keys():
        raise Unusable("mutation lists or target contents differ. Rerun both suites on the same changes.")
    gained = lost = uncertain = 0
    for key, previous in old.items():
        current = new[key]
        if "inconclusive" in (previous, current):
            uncertain += 1
        elif previous == current:
            continue
        elif current == "caught":
            gained += 1
        else:
            lost += 1
        print(f"{key[0]} / {key[1]}: {previous} -> {current}")
    print(f"{len(old)} compared, {gained} newly caught, {lost} lost, {uncertain} inconclusive.")
    if uncertain:
        return 2
    return 1 if lost else 0


def main(argv: list[str]) -> int:
    if argv in (["-h"], ["--help"]) or not argv:
        print(__doc__)
        return 0 if argv else 2
    if argv[0] == "--compare":
        if len(argv) != 3:
            raise Unusable("usage: mutate.py --compare BEFORE.json AFTER.json")
        return compare(Path(argv[1]), Path(argv[2]))
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, on_signal)
    root = git_path("--show-toplevel")
    backup = Backup(git_path("--absolute-git-dir") / "samesame")
    report_json = "--" in argv and "--json" in argv[:argv.index("--")]
    if found := backup.restore():
        print(f"Restored {found[0]} from an interrupted run.", file=sys.stderr if report_json else sys.stdout)
    if argv == ["--restore"]:
        if not found:
            print("Nothing to restore.")
        return 0

    if "--" not in argv:
        raise Unusable("put the test command after --")
    cut = argv.index("--")
    options, command = argv[:cut], argv[cut + 1 :]
    strict = "--strict" in options
    for flag in ("--strict", "--json"):
        if flag in options:
            options.remove(flag)
    only = None
    if "--only" in options:
        at = options.index("--only")
        if at + 1 >= len(options) or not options[at + 1].strip():
            raise Unusable("--only needs part of a mutation name")
        only = options[at + 1]
        del options[at : at + 2]
    timeout = 600.0
    if "--timeout" in options:
        at = options.index("--timeout")
        try:
            timeout = float(options[at + 1])
        except (IndexError, ValueError):
            raise Unusable("--timeout needs a number of seconds") from None
        if not math.isfinite(timeout) or timeout <= 0:
            raise Unusable("--timeout must be finite and positive")
        del options[at : at + 2]
    if len(options) != 1 or not command:
        raise Unusable("usage: mutate.py MUTATIONS.json [--only TEXT] [--timeout SECONDS] [--strict] [--json] -- TEST COMMAND...")
    mutations = load(Path(options[0]), root, only)

    code = run(command, timeout, report_json)
    if stopped:
        return 128 + stopped
    if code != 0:
        raise Unusable(f"the tests must pass before anything is broken ({'timed out' if code is None else f'exit {code}'})")

    results = []
    counts = {"caught": 0, "survived": 0, "inconclusive": 0}
    for name, path, original, mutated in mutations:
        if path.read_bytes() != original:
            raise Unusable(f"{path} changed during the run")
        backup.save(path, original, mutated)
        write(path, mutated)
        try:
            code = 0 if stopped else run(command, timeout, report_json)
        finally:
            restored = backup.restore()
        if stopped:
            print(f"Stopped by signal {stopped}. {path} is back to what it was.", file=sys.stderr)
            return 128 + stopped
        if restored is None:
            raise Unusable(f"missing recovery record for {path}, check the file manually")
        reset = not restored[1]
        if reset:
            print(f"{name}: original bytes returned before recovery. Check for generated files or test setup rewriting {path}.", file=sys.stderr)
        outcome = classify(code, strict, reset)
        counts[outcome] += 1
        results.append({"name": name, "file": str(path.relative_to(root)),
                        "change_id": digest(original) + digest(mutated),
                        "outcome": outcome, "returncode": code, "reset": reset})

    if report_json:
        print(json.dumps({"strict": strict, "command_id": digest(json.dumps(command).encode()),
                          "counts": counts, "results": results}))
    else:
        print("\n| What was broken | Tests |\n|---|---|")
        for result in results:
            code = result["returncode"]
            detail = "timed out" if code is None else f"signal {-code}" if code < 0 else f"exit {code}"
            label = "**survived**" if result["outcome"] == "survived" else f"{result['outcome']} ({detail})"
            print(f"| {result['name']} | {label} |")
        print(f"\n{counts['caught']} of {len(results)} caught.")
        if counts["inconclusive"]:
            print(f"{counts['inconclusive']} inconclusive. Check the test runner and retry.")
    if counts["inconclusive"]:
        return 2
    return 1 if counts["survived"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Unusable as e:
        print(f"mutate.py: {e}", file=sys.stderr)
        sys.exit(2)
