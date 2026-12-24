#!/usr/bin/env python3
"""Run two versions of a skill on the same requests and judge the results blind.

  tastetest.py make     --skill DIR --cases CASES.json --out DIR [--ref COMMIT]
  tastetest.py judge    OLD_DIR NEW_DIR --cases CASES.json --out VERDICTS.json
  tastetest.py show     VERDICTS.json
  tastetest.py triggers --skill DIR --cases TRIGGERS.json --out DIR [--ref COMMIT] [--rivals DIR]

make and triggers use the skill folder as it is on disk, or as it was at --ref.
Every command except show calls the `claude` CLI and costs money.
Exit codes: 0 done, 1 finished but some runs failed, 2 could not start.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRITERIA = {
    "opening": "Does the first screen or paragraph give the main point or the thing to do?",
    "fit": "Is the shape right for this use, with nothing the reader has to skip?",
    "read": "Does it read top to bottom without getting stuck: no repetition, no unexplained terms?",
    "correct": "Does it match the request? Are all the facts to check there, and none wrong or invented?",
    "intact": "Is anything broken: cut off, overlapping, badly formatted, unreadable in dark mode or on a phone?",
}
# Leave out the user's own settings, CLAUDE.md, skills and connectors, so that only the
# skill under test differs. Skills built into Claude Code stay: both versions get them.
ISOLATE = ["--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"]
# The answers to the test must not travel with the skill.
LEAVE_OUT = ("evals", "CHANGELOG.md", ".git")


class CannotStart(Exception):
    pass


def skill_name(folder: Path) -> str:
    text = (folder / "SKILL.md").read_text() if (folder / "SKILL.md").is_file() else ""
    head = re.match(r"---\n(.*?)\n---", text, re.S)
    name = re.search(r"^name:\s*[\"']?([\w-]+)", head.group(1), re.M) if head else None
    return name.group(1) if name else folder.name


def put_skill(skill: Path, ref: str | None, skills: Path) -> str:
    """Copy one version of the skill under `skills` and return its name."""
    draft = skills / ".draft"
    if ref is None:
        shutil.copytree(skill, draft, ignore=shutil.ignore_patterns(".git"))
    else:
        def git(*args: str) -> bytes:
            p = subprocess.run(["git", "-C", str(skill), *args], capture_output=True)
            if p.returncode:
                raise CannotStart(f"git {args[0]}: {p.stderr.decode().strip()}")
            return p.stdout
        # From inside the folder, git archive takes the folder alone, with paths relative to it.
        archive = git("archive", ref, ".")
        draft.mkdir(parents=True)
        subprocess.run(["tar", "-x", "-C", str(draft)], input=archive, check=True)
    for extra in LEAVE_OUT:
        path = draft / extra
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    if not (draft / "SKILL.md").is_file():
        raise CannotStart(f"no SKILL.md in {skill}" + (f" at {ref}" if ref else ""))
    name = skill_name(draft) if skill_name(draft) != ".draft" else skill.name
    draft.rename(skills / name)
    return name


def ask_claude(prompt: str, cwd: Path, a: argparse.Namespace, tools: str, timeout: int, *extra: str) -> list[dict]:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    command = ["claude", "-p", prompt, *ISOLATE, "--output-format", "stream-json", "--verbose", "--model", a.model,
               "--max-budget-usd", str(a.max_usd), "--tools", tools, "--allowedTools", tools, *extra]
    try:
        out = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or b""
    events = []
    for line in out.decode(errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return [e for e in events if isinstance(e, dict)]


def result(events: list[dict]) -> dict:
    return next((e for e in reversed(events) if e.get("type") == "result"), {})


def skills_used(events: list[dict]) -> list[str]:
    return [c["input"].get("skill", "") for e in events if e.get("type") == "assistant"
            for c in e["message"]["content"] if c.get("type") == "tool_use" and c["name"] == "Skill"]


def cost(events: list[dict]) -> float:
    return result(events).get("total_cost_usd") or 0.0


def load_cases(path: str) -> tuple[dict[str, dict], dict[str, str]]:
    try:
        data = json.loads(Path(path).read_text())
        cases = {c["id"]: c for c in data["cases"]}
        for c in cases.values():
            c["prompt"], c["facts"]
            if not re.fullmatch(r"[\w-]+", c["id"]) or Path(c["output"]).name != c["output"]:
                raise ValueError(f"case {c['id']}: id must be letters, digits, - or _, and output a plain file name")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CannotStart(f"cannot use {path}: {e!r}") from None
    if len(cases) != len(data["cases"]):
        raise CannotStart(f"{path}: two cases share an id")
    return cases, data.get("criteria") or CRITERIA


def fingerprint(case: dict) -> str:
    return hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:12]


def new_folder(path: str) -> Path:
    out = Path(path).resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise CannotStart(f"{out} already has results; choose a new --out")
    out.mkdir(parents=True, exist_ok=True)
    return out


def make(a: argparse.Namespace) -> int:
    cases, _ = load_cases(a.cases)
    if unknown := set(a.only or []) - set(cases):
        raise CannotStart(f"no such case: {', '.join(sorted(unknown))}")
    chosen = [c for c in cases.values() if not a.only or c["id"] in a.only]
    skill = Path(a.skill).resolve()
    with tempfile.TemporaryDirectory() as t:  # fail before spending anything
        name = put_skill(skill, a.ref, Path(t))
    out = new_folder(a.out)
    print(f"{len(chosen) * a.runs} runs with {a.model}, at most ${a.max_usd:g} each")

    def one(job: tuple[dict, int]) -> dict:
        case, n = job
        start = time.time()
        with tempfile.TemporaryDirectory(prefix="tastetest-") as t:
            root = Path(t)
            (root / ".claude/skills").mkdir(parents=True)
            put_skill(skill, a.ref, root / ".claude/skills")
            prompt = f"{case['prompt']}\n\nUse the {name} skill. Save the result as {case['output']} in the current folder. Do not ask questions."
            events = ask_claude(prompt, root, a, a.tools, a.timeout)
            made = root / case["output"]
            r = result(events)
            info = {
                "case": case["id"], "fingerprint": fingerprint(case), "ref": a.ref or "on disk",
                "model": next((e.get("model") for e in events if e.get("subtype") == "init"), None),
                # A run that broke says nothing about the skill. One that finished without a file does.
                "finished": bool(r) and not r.get("is_error"), "made": made.is_file(),
                "used_skill": name in skills_used(events),
                "seconds": round(time.time() - start), "usd": cost(events),
            }
            dest = out / f"{case['id']}-{n}"
            dest.mkdir()
            if made.is_file():
                shutil.copy(made, dest)
        (dest / "info.json").write_text(json.dumps(info, indent=1) + "\n")
        (dest / "log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        state = "ok" if info["made"] and info["finished"] else "no file" if info["finished"] else "RUN FAILED"
        print(f"{dest.name}: {state}, {info['seconds']}s, ${info['usd']:.3f}" + ("" if info["used_skill"] else ", skill NOT used"), flush=True)
        return info

    with ThreadPoolExecutor(a.jobs) as pool:
        infos = list(pool.map(one, [(c, n) for n in range(1, a.runs + 1) for c in chosen]))
    print(f"total ${sum(i['usd'] for i in infos):.2f}")
    return 0 if all(i["finished"] for i in infos) else 1


def shoot(page: Path, dest: Path) -> None:
    p = subprocess.run(["node", str(HERE / "shoot.mjs"), str(page), str(dest)], capture_output=True, text=True)
    if p.returncode:
        raise CannotStart(f"cannot screenshot {page}: {p.stderr.strip()}")


def read_verdict(text: str, criteria: dict[str, str]) -> dict | None:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        v = json.loads(match.group(0)) if match else None
        for s in "AB":
            v[s].update({k: int(v[s][k]) for k in criteria})  # judges sometimes write "4"
        fine = v["winner"] in ("A", "B", "tie") and all(1 <= v[s][k] <= 5 for s in "AB" for k in criteria)
    except (ValueError, KeyError, TypeError):
        return None
    return v if fine else None


def judge(a: argparse.Namespace) -> int:
    cases, criteria = load_cases(a.cases)
    old, new = Path(a.old).resolve(), Path(a.new).resolve()
    if Path(a.out).exists():
        raise CannotStart(f"{a.out} already exists; choose a new --out")
    names, skipped = [], []
    for name in sorted({d.name for side in (old, new) for d in side.iterdir() if (d / "info.json").is_file()}):
        try:
            pair = [json.loads((side / name / "info.json").read_text()) for side in (old, new)]
        except FileNotFoundError:
            skipped.append(f"{name}: only on one side")
            continue
        case = cases.get(pair[0]["case"])
        if not all(i["finished"] for i in pair):
            skipped.append(f"{name}: a run failed")
        elif not any(i["made"] for i in pair):
            skipped.append(f"{name}: neither side made a file")
        elif not case or any(i["fingerprint"] != fingerprint(case) for i in pair):
            raise CannotStart(f"{name} was not made from this version of {a.cases}")
        elif pair[0]["model"] != pair[1]["model"]:
            raise CannotStart(f"{name}: made with {pair[0]['model']} and {pair[1]['model']}; use one model")
        else:
            names.append((name, case))
    if not names:
        raise CannotStart("nothing to compare\n  " + "\n  ".join(skipped))
    print(f"{len(names) * 2} verdicts with {a.model}, at most ${a.max_usd:g} per attempt, two attempts each")

    shots = Path(tempfile.mkdtemp(prefix="tastetest-shots-"))
    try:
        for name, case in names:
            for side, folder in (("old", old), ("new", new)):
                made = folder / name / case["output"]
                dest = shots / side / name
                dest.mkdir(parents=True)
                if made.is_file():
                    shoot(made, dest) if made.suffix in (".html", ".htm") else shutil.copy(made, dest)
        # Each pair is judged twice with the sides swapped, to cancel out position bias.
        jobs = [(n, c, first) for n, c in names for first in random.sample(["old", "new"], 2)]

        def one(job: tuple[str, dict, str]) -> dict:
            name, case, first = job
            second = "new" if first == "old" else "old"
            with tempfile.TemporaryDirectory(prefix="tastetest-") as t:
                root = Path(t)
                shutil.copytree(shots / first / name, root / "A")
                shutil.copytree(shots / second / name, root / "B")
                files = "\n".join(str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file())
                shape = {s: {k: 0 for k in criteria} | {"problems": ["worst first, at most 3"]} for s in "AB"}
                prompt = "\n\n".join([
                    (HERE.parent / "judge.md").read_text().strip(),
                    "## Criteria\n" + "\n".join(f"- {k}: {v}" for k, v in criteria.items()),
                    "## Request\n" + case["prompt"],
                    "## Facts to check\n" + "\n".join(f"- {f}" for f in case["facts"]),
                    "## Files\n" + files,
                    "Answer with this JSON and nothing else, with your scores in place of the zeros:\n" + json.dumps(shape | {"winner": "A, B or tie", "why": "one sentence"}),
                ])
                verdict, usd, reply = None, 0.0, ""
                for _ in range(2):
                    events = ask_claude(prompt, root, a, "Read", a.timeout)
                    usd += cost(events)
                    reply = result(events).get("result") or ""
                    if verdict := read_verdict(reply, criteria):
                        break
            row = {"name": name, "case": case["id"], "A": first, "B": second, "usd": usd, "verdict": verdict}
            if not verdict:
                row["reply"] = reply  # keep what came back, so the failure can be explained
            row["winner"] = verdict and ("tie" if verdict["winner"] == "tie" else row[verdict["winner"]])
            print(f"{name}: {row['winner'] or 'NO VERDICT'}", flush=True)
            return row

        with ThreadPoolExecutor(a.jobs) as pool:
            rows = list(pool.map(one, jobs))
    finally:
        shutil.rmtree(shots, ignore_errors=True)
    data = {"judge": a.model, "criteria": criteria, "skipped": skipped, "rows": rows}
    Path(a.out).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print()
    return show(a)


def show(a: argparse.Namespace) -> int:
    data = json.loads(Path(a.out).read_text())
    keys = list(data["criteria"])
    rows = [r for r in data["rows"] if r["verdict"]]
    for line in data["skipped"]:
        print(f"skipped {line}")
    print(f"{len(rows)} of {len(data['rows'])} verdicts, ${sum(r['usd'] for r in data['rows']):.2f}. Cells are mean old -> new, out of 5.\n")
    if not rows:
        return 1

    def mean(rs: list[dict], side: str, key: str) -> float:
        return statistics.mean(r["verdict"]["A" if r["A"] == side else "B"][key] for r in rs)

    print("| Case | " + " | ".join(keys) + " | old won : tie : new won |\n|" + "---|" * (len(keys) + 2))
    for case in [*dict.fromkeys(r["case"] for r in rows), None]:
        rs = [r for r in rows if case in (None, r["case"])]
        cells = [f"{mean(rs, 'old', k):.1f} -> {mean(rs, 'new', k):.1f}" for k in keys]
        wins = " : ".join(str(sum(r["winner"] == w for r in rs)) for w in ("old", "tie", "new"))
        print(f"| {case or '**all**'} | " + " | ".join(cells) + f" | {wins} |")
    pairs: dict[str, list[str]] = {}
    for r in rows:
        pairs.setdefault(r["name"], []).append(r["winner"])
    both = [w for w in pairs.values() if len(w) == 2]
    print(f"\nSame verdict after swapping sides: {sum(w[0] == w[1] for w in both)} of {len(both)} pairs.")
    if "correct" in keys and mean(rows, "new", "correct") < mean(rows, "old", "correct"):
        print("\"correct\" went down. Read those results before calling the new version better.")
    return 0 if len(rows) == len(data["rows"]) and not data["skipped"] else 1


def triggers(a: argparse.Namespace) -> int:
    try:
        cases = json.loads(Path(a.cases).read_text())
        [(c["query"], c["should_trigger"]) for c in cases]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CannotStart(f"cannot use {a.cases}: {e!r}") from None
    skill = Path(a.skill).resolve()
    with tempfile.TemporaryDirectory(prefix="tastetest-") as t:
        root = Path(t)
        skills = root / ".claude/skills"
        skills.mkdir(parents=True)
        name = put_skill(skill, a.ref, skills)
        for rival in sorted(Path(a.rivals).iterdir()) if a.rivals else []:
            if (rival / "SKILL.md").is_file() and skill_name(rival) != name and not (skills / rival.name).exists():
                (skills / rival.name).mkdir()
                shutil.copy(rival / "SKILL.md", skills / rival.name)
        out = new_folder(a.out)
        print(f"{len(cases) * a.runs} runs with {a.model}, at most ${a.max_usd:g} each")

        def one(job: tuple[int, int]) -> tuple[int, bool | None, float]:
            events = ask_claude(cases[job[0]]["query"], root, a, "Skill,Read", a.timeout, "--max-turns", "2")
            fired, r = name in skills_used(events), result(events)
            # Running out of turns is expected here. Any other error is a run that did not happen.
            ran = fired or (bool(r) and (not r.get("is_error") or r.get("subtype") == "error_max_turns"))
            return job[0], fired if ran else None, cost(events)

        with ThreadPoolExecutor(a.jobs) as pool:
            done = list(pool.map(one, [(i, n) for i in range(len(cases)) for n in range(a.runs)]))
    rows = []
    for i, c in enumerate(cases):
        fired = [f for j, f, _ in done if j == i and f is not None]
        right = bool(fired) and (sum(fired) * 2 > len(fired)) == c["should_trigger"]
        rows.append({**c, "fired": sum(fired), "runs": len(fired), "right": right})
        print(f"{'ok ' if right else 'BAD'} fired {sum(fired)}/{len(fired)}, should {'' if c['should_trigger'] else 'not '}fire: {c['query'][:70]!r}")
    (out / "triggers.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    print(f"{sum(r['right'] for r in rows)} of {len(rows)} right, ${sum(d[2] for d in done):.2f}")
    return 0 if all(r["runs"] == a.runs for r in rows) else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    for name, run in (("make", make), ("judge", judge), ("triggers", triggers)):
        s = sub.add_parser(name)
        s.set_defaults(run=run)
        s.add_argument("--cases", required=True)
        s.add_argument("--out", required=True)
        s.add_argument("--model", default="sonnet")
        s.add_argument("--jobs", type=int, default=4, help="runs at once")
        s.add_argument("--max-usd", type=float, default=1.0, help="spending cap for each claude run")
        s.add_argument("--timeout", type=int, default=900, help="seconds for each claude run")
        if name == "judge":
            s.add_argument("old")
            s.add_argument("new")
            continue
        s.add_argument("--skill", required=True)
        s.add_argument("--ref", help="git commit, tag or branch; default is the folder as it is on disk")
        s.add_argument("--runs", type=int, default=2, help="runs of each case")
        if name == "make":
            s.add_argument("--only", nargs="+", metavar="ID")
            s.add_argument("--tools", default="Skill,Read,Write,Edit,Glob,Grep", help="tools the skill may use without asking; add Bash only for skills you trust")
        else:
            s.add_argument("--rivals", help="folder of other skills to compete with")
    s = sub.add_parser("show")
    s.set_defaults(run=show)
    s.add_argument("out", metavar="VERDICTS.json")
    a = p.parse_args()
    if a.command != "show" and not shutil.which("claude"):
        raise CannotStart("the claude command is not on PATH")
    return a.run(a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CannotStart as e:
        print(f"tastetest.py: {e}", file=sys.stderr)
        sys.exit(2)
