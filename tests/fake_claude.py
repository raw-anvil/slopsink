#!/usr/bin/env python3
"""Stands in for the claude CLI so the tests need no network and no money.

The skill under test is a SKILL.md whose body says GOOD, BAD, SILENT (makes no file) or
CRASH (the run itself fails). The judge likes files that contain GOOD.
"""
import json
import os
import sys
from pathlib import Path

prompt = sys.argv[sys.argv.index("-p") + 1]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"prompt": prompt, "args": sys.argv[1:], "files": sorted(str(p) for p in Path().rglob("*") if p.is_file())}) + "\n")


def say(**event):
    if event.get("type") == "result":
        if os.environ.get("FAKE_COST") == "missing":
            event.pop("total_cost_usd", None)
        if os.environ.get("FAKE_COST") == "zero":
            event["total_cost_usd"] = 0
    print(json.dumps(event))


def use(skill):
    say(type="assistant", message={"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": skill}}]})


say(type="system", subtype="init", model=os.environ.get("FAKE_MODEL", "fake-1"))
answer = "done"
if Path("A").is_dir():
    mode = os.environ.get("FAKE_JUDGE", "fair")
    good = {s: any(b"GOOD" in p.read_bytes() for p in Path(s).iterdir()) for s in "AB"}
    if mode == "miss_good_first" and good["A"]:
        mode = "mumble"
    first = mode == "first"
    score = {s: 5 if (s == "A" if first else good[s]) else 2 for s in "AB"}
    keys = ["opening", "fit", "read", "correct", "intact"]
    winner = "tie" if score["A"] == score["B"] else max("AB", key=score.get)
    answer = "no idea" if mode == "mumble" else json.dumps({s: {k: str(score[s]) if mode == "strings" else score[s] for k in keys} for s in "AB"} | {"winner": winner, "why": "x"})
elif not Path(".claude/skills").exists():
    Path("out.md").write_text("PLAIN")
else:
    skill = next(Path(".claude/skills").glob("demo/SKILL.md"))
    body = skill.read_text()
    if "CRASH" in body:
        say(type="result", is_error=True, subtype="error_during_execution", total_cost_usd=0)
        sys.exit(1)
    if "Use the demo skill" in prompt:
        use("demo")
        if "SILENT" not in body:
            Path("out.md").write_text("GOOD" if "GOOD" in body else "BAD")
    elif "demo" in prompt:
        use("demo")
    else:
        use("other")
say(type="result", is_error=False, subtype="success", total_cost_usd=0.01, result=answer)
