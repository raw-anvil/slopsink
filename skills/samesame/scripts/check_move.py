#!/usr/bin/env python3
"""Check that a Python file move is only a move.

  check_move.py BASE --old OLD.MODULE.PATH... [--net TEST_FILE...]

BASE is the commit before the move. The working tree is compared with it, so commit or
stage the move first (git pairs renames only for files it knows about).

Fails (exit 1) when
  - a requested module is missing in BASE or git cannot pair it with a new file
  - an old module still exists, or anything still refers to it
  - a moved file changed in more than its top-level imports
  - a --net test file changed in more than its top-level imports
Other Python files that changed beyond imports are listed for you to read; they do not fail.
Exit 2 means the check could not run.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path


class Unusable(Exception):
    pass


def git(*args: str, ok: tuple[int, ...] = (0,)) -> str:
    p = subprocess.run(["git", "-c", "core.quotePath=false", *args], capture_output=True)
    if p.returncode not in ok:
        raise Unusable(f"git {args[0]} failed: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout.decode(errors="surrogateescape")


def imported_names(path: str, source: str) -> list[tuple[int, str]]:
    """Absolute dotted names of everything a file imports, including `from . import x`."""
    folder = Path(path).parent
    # The importable name starts at the highest folder that is still a package.
    parts = list(folder.parts)
    start = len(parts)
    while start and Path(*parts[:start], "__init__.py").is_file():
        start -= 1
    if start == len(parts):  # no __init__.py: assume the repository root, or src/
        start = 1 if parts[:1] == ["src"] else 0
    package = parts[start:]
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            stem = ".".join([*base, *([node.module] if node.module else [])])
            names += [(node.lineno, f"{stem}.{a.name}" if stem else a.name) for a in node.names]
    return names


def is_module(path: str, old: str) -> bool:
    stem = old.replace(".", "/")
    return ("/" + path).endswith((f"/{stem}.py", f"/{stem}/__init__.py"))


def references(old: str, files: list[str]) -> list[str]:
    hits = set()
    dotted, slashed = re.escape(old), re.escape(old.replace(".", "/"))
    # shop.pricing must not match shop.pricing_v2, nor new.shop.pricing.
    pattern = rf"(^|[^A-Za-z0-9_.]){dotted}([^A-Za-z0-9_]|$)|(^|[^A-Za-z0-9_]){slashed}([^A-Za-z0-9_]|$)"
    for line in git("grep", "--untracked", "-InE", pattern, ok=(0, 1)).splitlines():
        hits.add(line)
    seen = {tuple(h.split(":", 2)[:2]) for h in hits}
    for path in files:
        if is_module(path, old) and Path(path).is_file():
            hits.add(f"{path}: the old module still exists")
        if not path.endswith(".py") or not Path(path).is_file():
            continue
        try:
            names = imported_names(path, Path(path).read_text())
        except (SyntaxError, ValueError):
            print(f"  note: {path} does not parse, so only its text was searched")
            continue
        for lineno, name in names:
            if (name == old or name.startswith(old + ".")) and (path, str(lineno)) not in seen:
                hits.add(f"{path}:{lineno}: imports {name}")
    return sorted(hits)


def without_imports(source: str) -> str:
    tree = ast.parse(source)
    tree.body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    return ast.dump(tree)


def same_body(base: str, before: str, after: str) -> bool:
    try:
        return without_imports(git("show", f"{base}:{before}")) == without_imports(Path(after).read_text())
    except (SyntaxError, ValueError) as e:
        raise Unusable(f"cannot compare {after}: {e}") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base")
    parser.add_argument("--old", nargs="+", required=True, metavar="MODULE")
    parser.add_argument("--net", nargs="*", default=[], metavar="TEST_FILE")
    args = parser.parse_args()
    if Path(git("rev-parse", "--show-toplevel").strip()).resolve() != Path.cwd().resolve():
        raise Unusable("run this from the top folder of the repository")
    git("rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")

    tracked = git("ls-files", "-cz").split("\0")
    untracked = git("ls-files", "-oz", "--exclude-standard").split("\0")
    files = [path for path in tracked + untracked if path.endswith(".py")]
    problems = 0
    for old in args.old:
        if not re.fullmatch(r"\w+(\.\w+)*", old):
            raise Unusable(f"--old takes a dotted module path, not {old}")
        hits = references(old, files)
        print(f"[old path] {old}: {len(hits)} left")
        for hit in hits:
            print(f"  {hit}")
        problems += len(hits)

    moved, edited, unpaired = {}, [], []
    changes = iter(git("diff", "-M", "--name-status", "-z", args.base, "--").split("\0"))
    for status in changes:
        if not status:
            break
        paths = [next(changes)]
        if status[0] in "RC":
            paths.append(next(changes))
        if not paths[-1].endswith(".py"):
            continue
        if status[0] == "R":
            moved[paths[0]] = paths[1]
        elif status[0] == "M" and not same_body(args.base, paths[0], paths[0]):
            edited.append(paths[0])
        elif status[0] in "AD":
            unpaired.append(f"{paths[0]} ({'added' if status[0] == 'A' else 'deleted'})")

    base_files = git("ls-tree", "-r", "--name-only", "-z", args.base).split("\0")
    for old in args.old:
        sources = [path for path in base_files if is_module(path, old)]
        if not sources:
            print(f"[unverified] {old}: not found in base. Check --old and the base commit.")
            problems += 1
        for source in sources:
            if source not in moved:
                print(f"[unverified] {source}: not paired with a destination. Stage the move or compare manually.")
                problems += 1

    for before, after in moved.items():
        same = same_body(args.base, before, after)
        print(f"[moved] {before} -> {after}: {'imports only' if same else 'CHANGED beyond imports'}")
        problems += not same
    for path in args.net:
        now = moved.get(path, path)
        if git("ls-tree", args.base, "--", path) == "" or not Path(now).is_file():
            print(f"[net] {path}: missing before or after the move")
            problems += 1
        elif now == path:
            same = same_body(args.base, path, now)
            print(f"[net] {path}: {'imports only' if same else 'CHANGED beyond imports, run mutate.py again'}")
            problems += not same
        else:
            print(f"[net] {path}: moved, see above")

    rest = [p for p in edited if p not in args.net] + unpaired
    rest.extend(f"{p} (untracked)" for p in untracked if p.endswith(".py"))
    if rest:
        print("[read these] changed beyond imports, or not paired as a move:")
        for item in rest:
            print(f"  {item}")
    print("FAIL" if problems else "OK: the move checks passed. Now run the tests.")
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Unusable as e:
        print(f"check_move.py: {e}", file=sys.stderr)
        sys.exit(2)
