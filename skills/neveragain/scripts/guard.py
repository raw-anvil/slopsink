#!/usr/bin/env python3
"""Stop a mistake that already happened, using a Claude Code hook in the project.

  guard.py status          inspect the project hook and script without executing them
  guard.py check           run every guard against its own examples
  guard.py history [--all] show the latest 10 matches per guard or all matches
  guard.py install [--local]   copy this file into the project and add the hook to its settings
  guard.py remove [--local]  remove both registrations or only the local one (guards stay)
  guard.py hook            what the hook runs: reads one tool call on stdin

Run it from the project folder. Guards live in .claude/neveragain/guards.json, a list of
  {"name", "on": "command" or "write", "match": REGEX, "path": REGEX (write only, optional),
   "say": what to do instead, "seen": [where it happened], "blocks": [...], "allows": [...]}
Examples are commands, or {"path", "text", optional "before"} for "write".

Exit codes: 0 fine, 1 a guard is wrong, 2 could not run.
This catches slips. It is not a security boundary: there are many ways to spell a command.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

HOME = Path(".claude/neveragain")
MATCHER = "Bash|PowerShell|Edit|Write"
# A missing script would make python3 exit 2, which Claude Code reads as "block this call".
COMMAND = 'f="$CLAUDE_PROJECT_DIR/.claude/neveragain/guard.py"; [ ! -f "$f" ] || python3 "$f" hook'


class Unusable(Exception):
    pass


def load(folder: Path) -> list[dict]:
    path = folder / HOME / "guards.json"
    try:
        guards = json.loads(path.read_text())
        for g in guards:
            if g["on"] not in ("command", "write") or not isinstance(g["say"], str) or not g["name"]:
                raise ValueError(f"{g['name']}: \"on\" must be command or write, and \"say\" text")
            re.compile(g["match"]), re.compile(g.get("path", ""))
    except (OSError, ValueError, KeyError, TypeError, re.error) as e:
        raise Unusable(f"cannot use {path}: {e!r}") from None
    return guards


def stops(guard: dict, tool: str, call: dict, cwd: str | None = ".") -> bool:
    """Would this guard stop this tool call?"""
    if guard["on"] == "command":
        return tool not in ("Edit", "Write") and bool(re.search(guard["match"], call.get("command") or ""))
    if tool not in ("Edit", "Write"):
        return False
    path = (call.get("file_path") or "").replace("\\", "/")
    if not re.search(guard.get("path", ""), path):
        return False
    if tool == "Edit":
        before, after = call.get("old_string") or "", call.get("new_string") or ""
    else:
        try:
            before = Path(cwd, path).read_text(errors="replace") if cwd is not None else ""
        except OSError:
            before = ""
        after = call.get("content") or ""
    # Only what the call adds. Working next to an old occurrence, or removing it, is fine.
    return len(re.findall(guard["match"], after)) > len(re.findall(guard["match"], before))


def hook() -> int:
    call = json.load(sys.stdin)
    for guard in load(Path(os.environ.get("CLAUDE_PROJECT_DIR") or ".")):
        if stops(guard, call["tool_name"], call["tool_input"], call.get("cwd") or "."):
            reason = f"neveragain: {guard['name']}. {guard['say']} If this call is right, ask the user. Do not reword it to get past the guard."
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))
            break
    return 0


def check() -> int:
    guards, wrong = load(Path()), 0
    for g in guards:
        problems, overlaps = [], []
        for kind, want in (("blocks", True), ("allows", False)):
            examples = g.get(kind, [])
            if not isinstance(examples, list):
                problems.append(f'"{kind}" must be an array of examples')
                continue
            if not examples:
                problems.append(f"\"{kind}\" is empty: add a real example")
            for index, x in enumerate(examples):
                if g["on"] == "command":
                    if not isinstance(x, str) or not x.strip():
                        problems.append(f"{kind}[{index}] needs a command string")
                        continue
                    tool, call = "Bash", {"command": x}
                else:
                    if (not isinstance(x, dict) or not isinstance(x.get("path"), str)
                            or not x["path"].strip() or not isinstance(x.get("text"), str)
                            or not isinstance(x.get("before", ""), str)):
                        problems.append(f"{kind}[{index}] needs path and text strings, optionally before")
                        continue
                    tool, call = "Edit", {"file_path": x["path"], "old_string": x.get("before", ""),
                                          "new_string": x["text"]}
                if stops(g, tool, call) != want:
                    problems.append(f"should {'block' if want else 'allow'}: {json.dumps(x)}")
                elif not want:
                    for other in guards:
                        if other is not g and stops(other, tool, call):
                            overlaps.append(f"allowed here but blocked by {other['name']}: {json.dumps(x)}")
        wrong += bool(problems)
        history_items = g.get("seen", [])
        seen = len(history_items) if isinstance(history_items, list) else 0
        print(f"{'WRONG' if problems else 'ok   '} {g['name']} (seen {seen} time{'s' * (seen != 1)})")
        for note in overlaps:
            print(f"        review: {note}")
        for p in problems:
            print(f"        {p}")
    print(f"{len(guards) - wrong} of {len(guards)} guards behave as described.")
    return 1 if wrong else 0


def history(show_all: bool = False) -> int:
    guards = load(Path())
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    # Where Claude Code keeps transcripts. This is not a documented interface and may move.
    project = Path.cwd().resolve()
    folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(project))
    excluded = 0
    directories = {}
    calls = {}
    for file in folder.rglob("*.jsonl") if folder.is_dir() else []:
        for line in file.read_text(errors="replace").splitlines():
            try:
                event = json.loads(line)
                if event.get("type") != "assistant":
                    continue
                # Distinct paths such as app-one and app_one share a transcript key.
                cwd = event.get("cwd")
                if isinstance(cwd, str) and cwd not in directories:
                    try:
                        directories[cwd] = Path(cwd).is_absolute() and Path(cwd).resolve().is_relative_to(project)
                    except (OSError, RuntimeError, ValueError):
                        directories[cwd] = False
                if cwd is not None and (not isinstance(cwd, str) or not directories[cwd]):
                    excluded += 1
                    continue
                content = event["message"]["content"]
                for c in content:
                    if c.get("type") == "tool_use":
                        calls[c["id"]] = (str(event.get("timestamp") or ""), c["name"], c["input"], cwd is None)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    if excluded:
        print(f"Skipped {excluded} assistant events with an outside or invalid working directory.")
    if not calls:
        raise Unusable(f"no usable project calls in {folder}")
    relevant = [c for c in calls.values() if c[1] in MATCHER.split("|")]
    print(f"{len(relevant)} past commands and edits in the project transcript folder.")
    if unknown := sum(c[3] for c in relevant):
        print(f"Review: {unknown} calls lack cwd. Project membership inferred from folder only.")
    for g in guards:
        # Full writes have no previous content in the transcript. Never consult
        # the current file to guess what it contained at the time of the call.
        hits, possible = [], []
        for when, tool, call, _ in relevant:
            if stops(g, tool, call, cwd=None):
                (possible if tool == "Write" else hits).append((when, call))
        print(f"\n{g['name']}: would have stopped {len(hits)}")
        for group in (hits, possible):
            if group is possible and possible:
                print(f"  {len(possible)} possible Write matches (previous content unknown)")
            if not show_all and len(group) > 10:
                print(f"  Showing latest 10 of {len(group)}. Use history --all for the rest.")
            ordered = sorted(group, key=lambda h: h[0])
            for when, call in ordered if show_all else ordered[-10:]:
                text = call.get("command") or call.get("file_path") or ""
                print(f"  {when[:16]}  {' '.join(text.split())[:140]}")
    return 0


def read_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        groups = data.get("hooks", {}).get("PreToolUse", [])
        if not isinstance(groups, list) or any(
            not isinstance(group, dict) or not isinstance(group.get("hooks", []), list)
            or any(not isinstance(h, dict) for h in group.get("hooks", []))
            for group in groups
        ):
            raise ValueError("expected PreToolUse groups with a list of hooks")
    except (ValueError, AttributeError) as e:
        raise Unusable(f"{path} is not valid settings JSON, so it was left alone: {e}") from None
    return data


def without_hook(settings: dict) -> bool:
    """Take our hook out. Returns whether it was there."""
    groups = settings.get("hooks", {}).get("PreToolUse", [])
    kept, found = [], False
    for group in groups:
        others = [h for h in group.get("hooks", []) if h.get("command") != COMMAND]
        found |= len(others) != len(group.get("hooks", []))
        if others or not group.get("hooks"):
            kept.append({**group, "hooks": others} if "hooks" in group else group)
    if found:
        settings["hooks"]["PreToolUse"] = kept
        if not kept:
            del settings["hooks"]["PreToolUse"]
        if not settings["hooks"]:
            del settings["hooks"]
    return found


def save(path: Path, settings: dict) -> None:
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")


def install(local: bool) -> int:
    target = Path(".claude") / ("settings.local.json" if local else "settings.json")
    settings = read_settings(target)
    HOME.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != (HOME / "guard.py").resolve():
        shutil.copy(__file__, HOME / "guard.py")
    if not (HOME / "guards.json").exists():
        (HOME / "guards.json").write_text("[]\n")
    groups = settings.get("hooks", {}).get("PreToolUse", [])
    if any(h.get("command") == COMMAND for g in groups for h in g.get("hooks", [])):
        print(f"{target} already has the hook.")
        return 0
    entry = {"matcher": MATCHER, "hooks": [{"type": "command", "command": COMMAND, "timeout": 10}]}
    settings.setdefault("hooks", {}).setdefault("PreToolUse", []).append(entry)
    save(target, settings)
    print(f"Added the hook to {target}. Guards go in {HOME / 'guards.json'}.")
    return 0


def status() -> int:
    """Inspect project files only. Never execute a potentially edited installed script."""
    problems = []
    registrations = 0
    for name in ("settings.json", "settings.local.json"):
        path = Path(".claude") / name
        settings = read_settings(path)
        if settings.get("disableAllHooks") is True:
            problems.append(f"{path} declares disableAllHooks")
        for group in settings.get("hooks", {}).get("PreToolUse", []):
            for entry in group.get("hooks", []):
                if entry.get("command") != COMMAND:
                    continue
                registrations += 1
                print(f"Registered in {path}")
                if group.get("matcher") != MATCHER or entry.get("type") != "command":
                    problems.append(f"{path} differs from the standard hook definition")
    if registrations != 1:
        problems.append(f"found {registrations} registrations, expected one")
    installed = HOME / "guard.py"
    if not installed.is_file():
        problems.append(f"{installed} is missing")
    elif installed.resolve() == Path(__file__).resolve():
        print("Running the installed copy. Use the plugin script to compare versions.")
    elif installed.read_bytes() != Path(__file__).read_bytes():
        problems.append(f"{installed} differs from this script. Review local changes before reinstalling.")
    if not (HOME / "guards.json").is_file() or not load(Path()):
        problems.append("no guards configured")
    for problem in problems:
        print(f"Review: {problem}")
    if not problems:
        print("Project files look consistent. Run check and verify in a new session.")
    return int(bool(problems))


def remove(local: bool = False) -> int:
    names = ("settings.local.json",) if local else ("settings.json", "settings.local.json")
    paths = [Path(".claude") / name for name in names]
    for path, settings in [(p, read_settings(p)) for p in paths]:
        if without_hook(settings):
            save(path, settings)
            print(f"Removed the hook from {path}.")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["install"] or argv == ["install", "--local"]:
        return install("--local" in argv)
    if argv == ["history", "--all"]:
        return history(show_all=True)
    if argv == ["remove", "--local"]:
        return remove(local=True)
    commands = {"status": status, "hook": hook, "check": check, "history": history, "remove": remove}
    if len(argv) == 1 and argv[0] in commands:
        return commands[argv[0]]()
    print(__doc__)
    return 0 if argv in (["-h"], ["--help"]) else 2


if __name__ == "__main__":
    running_as_hook = sys.argv[1:] == ["hook"]
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:
        if not running_as_hook and not isinstance(e, Unusable):
            raise
        print(f"guard.py: {e}", file=sys.stderr)
        # As a hook, exit 1 reports the problem and lets the call through. Exit 2 would block
        # every command and edit, including the one that repairs guards.json.
        sys.exit(1 if running_as_hook else 2)
