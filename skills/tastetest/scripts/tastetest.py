#!/usr/bin/env python3
"""Run two versions of a skill on the same requests and judge the results blind.

  tastetest.py plan     --cases CASES.json [--triggers] [--runs N] [--only ID ...] [--max-usd USD]
  tastetest.py make     (--skill DIR | --baseline) --cases CASES.json --out DIR [--ref COMMIT]
  tastetest.py judge    OLD_DIR NEW_DIR --cases CASES.json --out VERDICTS.json [--retry PREVIOUS.json]
  tastetest.py show     VERDICTS.json [--review]
  tastetest.py show-triggers TRIGGERS.json
  tastetest.py triggers --skill DIR --cases TRIGGERS.json --out DIR [--ref COMMIT] [--rivals DIR]

make and triggers use the skill folder as it is on disk, or as it was at --ref.
Only make, judge and triggers call the `claude` CLI and cost money.
Exit codes: 0 done, 1 finished but some runs failed, 2 could not start.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRITERIA = {
    "opening": "Does the first screen or paragraph give the main point or the thing to do?",
    "fit": "Is the shape right for this use, with nothing the reader has to skip?",
    "read": "Does it read top to bottom without getting stuck: no repetition, no unexplained terms?",
    "correct": "Does it match the request? Are all the facts to check there, and none wrong or invented?",
    "intact": "Is anything broken: cut off, overlapping, badly formatted, unreadable in dark mode or on a phone?",
}
# Limit settings and connectors. User instructions can still apply in a fresh folder.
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


def cost(events: list[dict]) -> dict:
    """Keep reported spend separate from calls without a usable receipt."""
    value = result(events).get("total_cost_usd")
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return {"usd": value, "unpriced": 0}
    return {"usd": 0.0, "unpriced": 1}


def subtotal(rows: list[dict]) -> dict:
    return {"usd": sum(r["usd"] for r in rows),
            "unpriced": sum(r.get("unpriced", 0) for r in rows)}


def price(row: dict, digits: int = 2) -> str:
    amount = f"${row['usd']:.{digits}f}"
    count = row.get("unpriced", 0)
    if not count:
        return amount
    extra = f"{count} unpriced call{'s' if count != 1 else ''}"
    return f"{amount} reported + {extra}" if row["usd"] else extra


def load_cases(path: str) -> tuple[dict[str, dict], dict[str, str]]:
    try:
        data = json.loads(Path(path).read_text())
        if not isinstance(data, dict):
            raise ValueError("expected an object containing cases")
        criteria = data.get("criteria", CRITERIA)
        if not isinstance(criteria, dict) or not criteria:
            raise ValueError("criteria must map score names to questions")
        for name, question in criteria.items():
            if not name.strip() or not isinstance(question, str) or not question.strip():
                raise ValueError("criteria need nonblank score names and questions")
            if name == "problems":
                raise ValueError("criteria cannot use 'problems', reserved for the judge's issue list")
        cases = {c["id"]: c for c in data["cases"]}
        if not cases:
            raise ValueError("expected at least one case")
        for c in cases.values():
            if not isinstance(c["prompt"], str) or not isinstance(c["facts"], list):
                raise ValueError("expected a prompt string and a list of facts")
            if not isinstance(c["output"], str) or c["output"].casefold() in (
                "", ".", "..", "info.json", "log.jsonl", ".claude"
            ):
                raise ValueError(f"unusable output name: {c['output']!r}")
            if not re.fullmatch(r"[\w-]+", c["id"]) or Path(c["output"]).name != c["output"]:
                raise ValueError(f"case {c['id']}: id must be letters, digits, - or _, and output a plain file name")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CannotStart(f"cannot use {path}: {e!r}") from None
    if len(cases) != len(data["cases"]):
        raise CannotStart(f"{path}: two cases share an id")
    return cases, criteria


def fingerprint(case: dict) -> str:
    return hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:12]


def new_folder(path: str) -> Path:
    out = Path(path).resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise CannotStart(f"{out} already has results; choose a new --out")
    out.mkdir(parents=True, exist_ok=True)
    return out


def without_skill(tools: str) -> str:
    return ",".join(t for t in re.split(r"[,\s]+", tools) if t and t.lower() != "skill")


def select_cases(a: argparse.Namespace) -> list[dict]:
    cases, _ = load_cases(a.cases)
    if unknown := set(a.only or []) - set(cases):
        raise CannotStart(f"no such case: {', '.join(sorted(unknown))}")
    return [c for c in cases.values() if not a.only or c["id"] in a.only]


JUDGE_ATTEMPTS = 2


def plan(a: argparse.Namespace) -> int:
    if a.triggers:
        if a.only:
            raise CannotStart("--only selects generation cases, not trigger queries")
        cases = trigger_cases(a.cases)
        check_labels(cases)
        calls = len(cases) * a.runs
        cap = Decimal(str(a.max_usd))
        print(f"{len(cases)} queries, {calls} trigger calls. Configured maximum: ${calls * cap} at ${cap} per call.")
        return 0
    chosen = select_cases(a)
    pairs = len(chosen) * a.runs
    generations = pairs * 2
    verdicts = pairs * 2
    calls = generations + verdicts * JUDGE_ATTEMPTS
    cap = Decimal(str(a.max_usd))
    print("Selected: " + ", ".join(c["id"] for c in chosen))
    print(f"{pairs} pairs, {generations} generations, {verdicts} verdicts in both orders.")
    print(f"{generations + verdicts} calls without retries, up to {calls} including judge retries.")
    print(f"Configured maximum: ${calls * cap} at ${cap} per call. Trigger tests are separate.")
    return 0


def make(a: argparse.Namespace) -> int:
    chosen = select_cases(a)
    skill = Path(a.skill).resolve() if a.skill else None
    tools = a.tools
    name = None
    if skill:
        with tempfile.TemporaryDirectory() as t:
            name = put_skill(skill, a.ref, Path(t))
    else:
        if a.ref:
            raise CannotStart("--ref requires --skill")
        tools = without_skill(tools)
    out = new_folder(a.out)
    print(f"{len(chosen) * a.runs} runs with {a.model}, at most ${a.max_usd:g} each")

    def one(job: tuple[dict, int]) -> dict:
        case, n = job
        start = time.time()
        with tempfile.TemporaryDirectory(prefix="tastetest-") as t:
            root = Path(t)
            prompt = case["prompt"] + "\n\n"
            if skill:
                (root / ".claude/skills").mkdir(parents=True)
                put_skill(skill, a.ref, root / ".claude/skills")
                prompt += f"Use the {name} skill. "
            prompt += f"Save the result as {case['output']} in the current folder. Do not ask questions."
            events = ask_claude(prompt, root, a, tools, a.timeout)
            made = root / case["output"]
            r = result(events)
            info = {
                "case": case["id"], "fingerprint": fingerprint(case), "ref": (a.ref or "on disk") if skill else None,
                "baseline": not skill, "tools": tools, "max_usd": a.max_usd,
                "model": next((e.get("model") for e in events if e.get("subtype") == "init"), None),
                # A run that broke says nothing about the skill. One that finished without a file does.
                "finished": bool(r) and not r.get("is_error"), "made": made.is_file(),
                "used_skill": name in skills_used(events) if skill else bool(skills_used(events)),
                "seconds": round(time.time() - start), **cost(events),
            }
            dest = out / f"{case['id']}-{n}"
            dest.mkdir()
            if made.is_file():
                saved = shutil.copy(made, dest)
                info["output_sha256"] = hashlib.sha256(Path(saved).read_bytes()).hexdigest()
        (dest / "info.json").write_text(json.dumps(info, indent=1) + "\n")
        (dest / "log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        state = "ok" if info["made"] and info["finished"] else "no file" if info["finished"] else "RUN FAILED"
        print(f"{dest.name}: {state}, {info['seconds']}s, {price(info, 3)}" + ("" if info["baseline"] or info["used_skill"] else ", skill NOT used"), flush=True)
        return info

    with ThreadPoolExecutor(a.jobs) as pool:
        infos = list(pool.map(one, [(c, n) for n in range(1, a.runs + 1) for c in chosen]))
    print(f"Generation: {price(subtotal(infos))}")
    return 0 if all(i["finished"] for i in infos) else 1


def shoot(page: Path, dest: Path) -> None:
    p = subprocess.run(["node", str(HERE / "shoot.mjs"), str(page), str(dest)], capture_output=True, text=True)
    if p.returncode:
        raise CannotStart(f"cannot screenshot {page}: {p.stderr.strip()}")


def normalize_verdict(v: dict, criteria: dict[str, str]) -> dict:
    if v["winner"] not in ("A", "B", "tie"):
        raise ValueError("unknown verdict winner")
    for side in "AB":
        for key in criteria:
            score = v[side][key]
            if isinstance(score, str) and score.strip() in ("1", "2", "3", "4", "5"):
                score = int(score)
            if type(score) not in (int, float) or score not in range(1, 6):
                raise ValueError(f"{side}.{key} must be an integer from 1 to 5")
            v[side][key] = int(score)
    return v


def read_verdict(text: str, criteria: dict[str, str]) -> dict | None:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return normalize_verdict(json.loads(match.group(0)), criteria) if match else None
    except (ValueError, KeyError, TypeError):
        return None


def trial_id(shots: Path, model: str, rubric: str, criteria: dict, pairs: list, skipped: list) -> str:
    """Bind a retry to the same rendered files, side assignments and grading inputs."""
    files = [(str(p.relative_to(shots)), hashlib.sha256(p.read_bytes()).hexdigest())
             for p in sorted(shots.rglob("*")) if p.is_file()]
    context = [model, rubric, criteria, pairs, skipped, files]
    return hashlib.sha256(json.dumps(context).encode()).hexdigest()


def saved_cap(record: dict) -> float:
    cap = record.get("max_usd", 1.0)
    if type(cap) not in (float, int) or not 0 < cap < math.inf:
        raise CannotStart("invalid saved --max-usd")
    return cap


def previous_rows(path: str, identity: str, names: list[tuple[str, dict]]) -> tuple[dict, float, bool]:
    try:
        data = json.loads(Path(path).read_text())
        if data.get("trial_id") != identity:
            raise ValueError("trial inputs changed or the report predates retry support")
        audit_verdicts(data)
        rows = data["rows"]
        indexed = {(r["name"], r["A"]): r for r in rows}
        expected = {(name, side): case["id"] for name, case in names for side in ("old", "new")}
        if len(indexed) != len(rows) or {k: r["case"] for k, r in indexed.items()} != expected:
            raise ValueError("expected exactly one row per pair and order")
        for row in rows:
            if type(row["usd"]) not in (float, int) or not math.isfinite(row["usd"]) or row["usd"] < 0:
                raise ValueError("invalid prior cost")
            if type(row.get("unpriced", 0)) is not int or row.get("unpriced", 0) < 0:
                raise ValueError("invalid unpriced call count")
        return indexed, saved_cap(data), bool(data.get("checkpoint") or data.get("prior_interruption"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CannotStart(f"cannot retry {path}: {exc}") from None


def output_changed(info: dict, path: Path) -> bool:
    if path.is_file() != info["made"]:
        return True
    # Older generation records only captured whether the document existed.
    if not info["made"] or "output_sha256" not in info:
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() != info["output_sha256"]


def save_progress(out: Path, data: dict) -> None:
    """Leave the last complete JSON snapshot readable if the writer is interrupted."""
    draft = None
    try:
        with tempfile.NamedTemporaryFile(dir=out.parent, mode="w", encoding="utf-8", delete=False) as draft:
            draft.write(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
        os.replace(draft.name, out)
    except OSError as exc:
        if draft is not None:
            Path(draft.name).unlink(missing_ok=True)
        raise CannotStart(f"cannot save progress to {out}: {exc}") from None


def judge(a: argparse.Namespace) -> int:
    cases, criteria = load_cases(a.cases)
    old, new = Path(a.old).resolve(), Path(a.new).resolve()
    if not old.is_dir() or not new.is_dir():
        raise CannotStart("judge needs two existing generation directories")
    if old.samefile(new):
        raise CannotStart("judge needs two distinct generation directories")
    if Path(a.out).exists():
        raise CannotStart(f"{a.out} already exists; choose a new --out")
    names, skipped, generation, recorded = [], [], [], []
    for name in sorted({d.name for side in (old, new) for d in side.iterdir() if (d / "info.json").is_file()}):
        paths = [side / name / "info.json" for side in (old, new)]
        pair = [json.loads(path.read_text()) for path in paths if path.is_file()]
        recorded.extend(pair)
        if len(pair) != 2:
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
        elif any(output_changed(i, folder / name / case["output"])
                 for i, folder in zip(pair, (old, new))):
            skipped.append(f"{name}: output files changed since generation")
        elif any(i.get("baseline") for i in pair) and (
            not pair[0].get("baseline") or pair[1].get("baseline")
        ):
            raise CannotStart("put the baseline first and the skill second")
        elif any(bool(i.get("baseline")) == i["used_skill"] for i in pair):
            skipped.append(f"{name}: skill invocation did not match the requested comparison")
        elif pair[0].get("baseline") and pair[1].get("tools") is not None and (
            without_skill(pair[1]["tools"]) != pair[0]["tools"]
        ):
            raise CannotStart(f"{name}: use the same tools on both sides apart from Skill")
        elif pair[0].get("baseline") and not pair[0]["model"]:
            skipped.append(f"{name}: cannot verify the baseline model")
        else:
            names.append((name, case))
            generation.append(pair)
    baseline = any(pair[0].get("baseline") for pair in generation)
    if baseline and not all(pair[0].get("baseline") for pair in generation):
        raise CannotStart("the old directory mixes baseline and skill runs")
    if not names:
        print(f"Recorded generation cost: {price(subtotal(recorded))}")
        raise CannotStart("nothing to compare\n  " + "\n  ".join(skipped))
    unchecked = sum(i["made"] and "output_sha256" not in i for pair in generation for i in pair)
    if unchecked:
        print(f"Legacy records: {unchecked} outputs checked for presence only.")
    rubric = (HERE.parent / "judge.md").read_text().strip()

    shots = Path(tempfile.mkdtemp(prefix="tastetest-shots-"))
    try:
        for name, case in names:
            for side, folder in (("old", old), ("new", new)):
                made = folder / name / case["output"]
                dest = shots / side / name
                dest.mkdir(parents=True)
                if made.is_file():
                    shoot(made, dest) if made.suffix in (".html", ".htm") else shutil.copy(made, dest)
        identity = trial_id(shots, a.model, rubric, criteria, list(zip(names, generation)), skipped)
        previous, prior_cap, interrupted = previous_rows(a.retry, identity, names) if a.retry else ({}, 1.0, False)
        if a.max_usd is None:
            a.max_usd = min(1.0, prior_cap, *(saved_cap(info) for pair in generation for info in pair))
        reused = sum(r["verdict"] is not None for r in previous.values())
        pending = len(names) * 2 - reused
        print(f"{pending} verdicts with {a.model}, at most ${a.max_usd:g} per attempt, "
              f"up to {JUDGE_ATTEMPTS} attempts each. Reusing {reused} verdicts.")
        # Each pair is judged twice with the sides swapped, to cancel out position bias.
        jobs = [(n, c, first) for n, c in names for first in random.sample(["old", "new"], 2)]

        def one(job: tuple[str, dict, str]) -> dict:
            name, case, first = job
            prior = previous.get((name, first))
            second = "new" if first == "old" else "old"
            with tempfile.TemporaryDirectory(prefix="tastetest-") as t:
                root = Path(t)
                shutil.copytree(shots / first / name, root / "A")
                shutil.copytree(shots / second / name, root / "B")
                files = "\n".join(str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file())
                shape = {s: {k: 0 for k in criteria} | {"problems": ["worst first, at most 3"]} for s in "AB"}
                prompt = "\n\n".join([
                    rubric,
                    "## Criteria\n" + "\n".join(f"- {k}: {v}" for k, v in criteria.items()),
                    "## Request\n" + case["prompt"],
                    "## Facts to check\n" + "\n".join(f"- {f}" for f in case["facts"]),
                    "## Files\n" + files,
                    "Answer with this JSON and nothing else, with your scores in place of the zeros:\n" + json.dumps(shape | {"winner": "A, B or tie", "why": "one sentence"}),
                ])
                verdict, reply = None, ""
                charges = [prior] if prior else []
                for _ in range(JUDGE_ATTEMPTS):
                    events = ask_claude(prompt, root, a, "Read", a.timeout)
                    charges.append(cost(events))
                    reply = result(events).get("result") or ""
                    if verdict := read_verdict(reply, criteria):
                        break
            row = {"name": name, "case": case["id"], "A": first, "B": second, **subtotal(charges), "verdict": verdict}
            if not verdict:
                row["reply"] = reply  # keep what came back, so the failure can be explained
            row["winner"] = verdict and ("tie" if verdict["winner"] == "tie" else row[verdict["winner"]])
            return row

        data = {"trial_id": identity, "judge": a.model, "max_usd": a.max_usd, "criteria": criteria,
                "skipped": skipped, "generation_cost": subtotal(recorded)}
        if baseline:
            data["baseline"] = {
                label: {**subtotal([pair[index] for pair in generation]),
                        "seconds": sum(pair[index]["seconds"] for pair in generation)}
                for index, label in enumerate(("plain", "skill"))
            }
        # Reserve the exact destination before launching any billable verdicts.
        out = Path(a.out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            report_file = out.open("x", encoding="utf-8")
        except OSError as exc:
            raise CannotStart(f"cannot create verdict report {out}: {exc}") from None
        report_file.close()
        if interrupted:
            data["prior_interruption"] = True
        data["rows"] = [
            previous.get((name, first), {
                "name": name, "case": case["id"], "A": first, "B": "new" if first == "old" else "old",
                "verdict": None, "winner": None, "usd": 0, "unpriced": 0,
            })
            for name, case, first in jobs
        ]
        data["checkpoint"] = True
        save_progress(out, data)
        with ThreadPoolExecutor(a.jobs) as pool:
            futures = {pool.submit(one, job): i for i, job in enumerate(jobs)
                       if data["rows"][i]["verdict"] is None}
            for future in as_completed(futures):
                row = future.result()
                data["rows"][futures[future]] = row
                save_progress(out, data)
                print(f"{row['name']}: {row['winner'] or 'NO VERDICT'}", flush=True)
        del data["checkpoint"]
        save_progress(out, data)
    finally:
        shutil.rmtree(shots, ignore_errors=True)
    print()
    return show(a)


def group_pairs(rows: list[dict]) -> dict[str, list[dict]]:
    pairs: dict[str, list[dict]] = {}
    for row in rows:
        pairs.setdefault(row["name"], []).append(row)
    return pairs


def complete_pair(pair: list[dict]) -> bool:
    return (len(pair) == 2 and all(r["verdict"] for r in pair)
            and {(r["A"], r["B"]) for r in pair} == {("old", "new"), ("new", "old")}
            and pair[0]["case"] == pair[1]["case"])


def summarize_pairs(pairs: dict[str, list[dict]], review: bool) -> None:
    counts = dict.fromkeys(("old", "tie", "new", "split", "incomplete"), 0)
    details = []
    for name, pair in pairs.items():
        valid = [r for r in pair if r["verdict"]]
        if not complete_pair(pair):
            outcome = "incomplete"
        elif valid[0]["winner"] != valid[1]["winner"]:
            outcome = "split"
        else:
            outcome = valid[0]["winner"]
        counts[outcome] += 1
        if not review:
            continue
        problems = []
        lower = False
        for r in valid:
            v = r["verdict"]
            new, old = (v["A"], v["B"]) if r["A"] == "new" else (v["B"], v["A"])
            lower |= new.get("correct", 0) < old.get("correct", 0)
            issues = new.get("problems")
            if isinstance(issues, list):
                problems.extend(item.strip() for item in issues if isinstance(item, str) and item.strip())
        if outcome in ("new", "tie") and not lower:
            continue
        label = outcome + (", lower correct score" if lower else "")
        details.append(f"\n{name} ({label})")
        for r in valid:
            why = r["verdict"].get("why") or "No explanation"
            details.append(f"  A={r['A']}, B={r['B']} ({r['winner']}): {why}")
        for issue in dict.fromkeys(problems):
            details.append(f"  - New: {issue}")

    complete = len(pairs) - counts["incomplete"]
    print(f"\nSame verdict after swapping sides: {complete - counts['split']} of {complete} pairs.")
    print("Pairs: " + ", ".join(f"{n} {label}" for label, n in counts.items()))
    if review:
        print("\n".join(details) if details else "No pairs flagged for review.")


def audit_verdicts(data: dict) -> None:
    """Check saved A/B labels and the judge's tie instruction before aggregation."""
    criteria = data["criteria"]
    if not isinstance(criteria, dict) or not criteria:
        raise ValueError("expected named scoring criteria")
    for i, row in enumerate(data["rows"], 1):
        name = row["name"]
        if {row["A"], row["B"]} != {"old", "new"}:
            raise ValueError(f"{name} row {i} needs one old and one new side")
        if row["verdict"] is None:
            continue
        v = normalize_verdict(row["verdict"], criteria)
        winner = "tie" if v["winner"] == "tie" else row[v["winner"]]
        if row["winner"] != winner:
            raise ValueError(f"{name} row {i} winner conflicts with A/B labels")
        gaps = [v["A"][k] - v["B"][k] for k in criteria]
        if winner != "tie" and abs(sum(gaps)) <= 1 and all(abs(d) < 2 for d in gaps):
            print(f"Review {name} row {i}: scores meet the tie rule, judge chose {winner}. Verdict retained.")


def show(a: argparse.Namespace) -> int:
    try:
        data = json.loads(Path(a.out).read_text())
        audit_verdicts(data)
        return report(data, getattr(a, "review", False))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise CannotStart(f"cannot read {a.out}: {exc}") from None


def report(data: dict, review: bool) -> int:
    if data.get("checkpoint"):
        print("Unfinished checkpoint. Confirm the judge has stopped before retrying.")
    if data.get("checkpoint") or data.get("prior_interruption"):
        print("Costs may exclude in-flight calls from an unfinished run.")
    keys = list(data["criteria"])
    pairs = group_pairs(data["rows"])
    rows = [r for pair in pairs.values() if complete_pair(pair) for r in pair]
    received = sum(bool(r["verdict"]) for r in data["rows"])
    if "generation_cost" in data:
        print(f"Recorded generation cost (including skipped runs): {price(data['generation_cost'])}")
    if "baseline" in data:
        plain, skill = data["baseline"]["plain"], data["baseline"]["skill"]
        print("Old = no skill, new = with skill. Generation totals for compared pairs:")
        print(f"{price(plain, 3)} -> {price(skill, 3)}, {plain['seconds']}s -> {skill['seconds']}s summed across runs.")
    for line in data["skipped"]:
        print(f"skipped {line}")
    print(f"{received} of {len(data['rows'])} verdicts, {price(subtotal(data['rows']))}. Cells are mean old -> new, out of 5.\n")
    if len(rows) != len(data["rows"]):
        print(f"Scores and wins use only {len(rows) // 2} complete pairs. Costs include incomplete pairs.")
    if not rows:
        summarize_pairs(pairs, review)
        return 1

    def mean(rs: list[dict], side: str, key: str) -> float:
        return statistics.mean(r["verdict"]["A" if r["A"] == side else "B"][key] for r in rs)

    print("| Case | " + " | ".join(keys) + " | old won : tie : new won |\n|" + "---|" * (len(keys) + 2))
    by_case = {}
    for row in rows:
        by_case.setdefault(row["case"], []).append(row)
    for case, rs in [*by_case.items(), (None, rows)]:
        cells = [f"{mean(rs, 'old', k):.1f} -> {mean(rs, 'new', k):.1f}" for k in keys]
        wins = " : ".join(str(sum(r["winner"] == w for r in rs)) for w in ("old", "tie", "new"))
        print(f"| {case or '**all**'} | " + " | ".join(cells) + f" | {wins} |")
    if len({len(rs) for rs in by_case.values()}) > 1:
        counts = ", ".join(f"{case}={len(rs) // 2}" for case, rs in by_case.items())
        print(f"Uneven complete pairs: {counts}. The all row weights each pair equally.")
        print("New minus old in points, per pair vs equal weight per represented case:")
        for key in keys:
            pooled = mean(rows, "new", key) - mean(rows, "old", key)
            balanced = statistics.mean(mean(rs, "new", key) - mean(rs, "old", key)
                                       for rs in by_case.values())
            note = " (direction reverses)" if pooled * balanced < 0 and abs(balanced) > 1e-12 else ""
            print(f"  {key}: {pooled:+.2f} vs {balanced:+.2f}{note}")
    summarize_pairs(pairs, review)
    if "baseline" in data:
        deltas = [f"{k} {mean(rows, 'new', k) - mean(rows, 'old', k):+.2f}" for k in keys]
        print("With skill minus no skill (points): " + ", ".join(deltas))
    if "correct" in keys and mean(rows, "new", "correct") < mean(rows, "old", "correct"):
        print("\"correct\" went down. Read those results before calling the new version better.")
    return 0 if len(rows) == len(data["rows"]) and not data["skipped"] and not data.get("checkpoint") else 1


def trigger_cases(path: str) -> list[dict]:
    try:
        cases = json.loads(Path(path).read_text())
        if not isinstance(cases, list) or not cases:
            raise ValueError("expected a non-empty list")
        for case in cases:
            if not isinstance(case["query"], str) or not case["query"].strip() or type(case["should_trigger"]) is not bool:
                raise ValueError("expected query text and a boolean should_trigger")
        return cases
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CannotStart(f"cannot use {path}: {e!r}") from None


def check_labels(cases: list[dict]) -> None:
    seen = {}
    for index, case in enumerate(cases, 1):
        query, expected = case["query"], case["should_trigger"]
        first, label = seen.setdefault(query, (index, expected))
        if label != expected:
            raise CannotStart(f"conflicting should_trigger labels for identical queries in rows {first} and {index}")


def trigger_status(fired: int, runs: int, expected: bool, attempts: int) -> str:
    if not all(type(n) is int for n in (fired, runs, attempts)) or not 0 <= fired <= runs <= attempts:
        raise CannotStart("expected 0 <= fired <= runs <= attempts")
    if not runs or runs < attempts:
        return "incomplete"
    if fired * 2 == runs:
        return "split"
    if (fired * 2 > runs) == expected:
        return "ok"
    return "miss" if expected else "false positive"


def show_triggers(a: argparse.Namespace) -> int:
    rows = trigger_cases(a.out)
    try:
        check_labels(rows)
    except CannotStart:
        if all(type(r.get("usd")) in (int, float) for r in rows):
            print(f"Reported cost: {price(subtotal(rows))}")
        raise
    totals = dict.fromkeys(("ok", "miss", "false positive", "split", "incomplete"), 0)
    missed = unexpected = positives = negatives = 0
    for row in rows:
        fired, runs, expected = row.get("fired"), row.get("runs"), row["should_trigger"]
        attempts = row.get("attempts", runs)
        status = trigger_status(fired, runs, expected, attempts)
        totals[status] += 1
        if expected:
            positives += runs
            missed += runs - fired
        else:
            negatives += runs
            unexpected += fired
        failures = f"{attempts - runs} failed" if "attempts" in row else "failures unknown"
        print(f"{status}  fired {fired}/{runs} valid runs, {failures}, "
              f"should {'' if expected else 'not '}fire: {row['query'][:70]!r}")
    print(f"{totals['ok']} of {len(rows)} right, {totals['split']} split, {totals['incomplete']} incomplete.")
    if positives:
        print(f"Valid runs: {missed}/{positives} missed.")
    if negatives:
        print(f"Valid runs: {unexpected}/{negatives} unexpected activations.")
    if all(type(r.get("usd")) in (int, float) for r in rows):
        print(f"Reported cost: {price(subtotal(rows))}")
    if any("attempts" not in r for r in rows):
        print("Legacy report: failed attempt counts unknown. Using recorded runs only.")
    return int(bool(totals["incomplete"]))


def triggers(a: argparse.Namespace) -> int:
    cases = trigger_cases(a.cases)
    check_labels(cases)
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

        def one(job: tuple[int, int]) -> tuple[int, bool | None, dict]:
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
        status = trigger_status(sum(fired), len(fired), c["should_trigger"], a.runs)
        right = None if status in ("split", "incomplete") else status == "ok"
        rows.append({**c, "fired": sum(fired), "runs": len(fired), "attempts": a.runs,
                     "right": right, "status": status, **subtotal([charge for j, _, charge in done if j == i])})
    path = out / "triggers.json"
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    return show_triggers(argparse.Namespace(out=str(path)))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    for name, run in (("plan", plan), ("make", make), ("judge", judge), ("triggers", triggers)):
        s = sub.add_parser(name)
        s.set_defaults(run=run)
        s.add_argument("--cases", required=True)
        s.add_argument("--max-usd", type=float, default=None if name == "judge" else 1.0,
                       help="per-call cap in USD (default $1, judge inherits lower saved caps)")
        if name != "judge":
            s.add_argument("--runs", type=int, default=2, help="runs of each case")
        if name in ("plan", "make"):
            s.add_argument("--only", nargs="+", metavar="ID")
        if name == "plan":
            s.add_argument("--triggers", action="store_true", help="plan trigger calls instead of a paired comparison")
            continue
        s.add_argument("--out", required=True)
        s.add_argument("--model", default="sonnet")
        s.add_argument("--jobs", type=int, default=4, help="runs at once")
        s.add_argument("--timeout", type=int, default=900, help="seconds for each claude run")
        if name == "judge":
            s.add_argument("old")
            s.add_argument("new")
            s.add_argument("--retry", metavar="PREVIOUS.json", help="retry missing verdicts from the same trial")
            continue
        if name == "make":
            source = s.add_mutually_exclusive_group(required=True)
            source.add_argument("--skill")
            source.add_argument("--baseline", action="store_true", help="run without a skill or the Skill tool")
        else:
            s.add_argument("--skill", required=True)
        s.add_argument("--ref", help="git commit, tag or branch; default is the folder as it is on disk")
        if name == "make":
            s.add_argument("--tools", default="Skill,Read,Write,Edit,Glob,Grep", help="tools the skill may use without asking; add Bash only for skills you trust")
        else:
            s.add_argument("--rivals", help="folder of other skills to compete with")
    s = sub.add_parser("show-triggers")
    s.set_defaults(run=show_triggers)
    s.add_argument("out", metavar="TRIGGERS.json")
    s = sub.add_parser("show")
    s.set_defaults(run=show)
    s.add_argument("--review", action="store_true", help="explain losses, splits, incomplete pairs and correctness drops")
    s.add_argument("out", metavar="VERDICTS.json")
    a = p.parse_args()
    if getattr(a, "runs", 1) < 1 or getattr(a, "jobs", 1) < 1:
        raise CannotStart("--runs and --jobs must be positive")
    if getattr(a, "max_usd", None) is not None and (not math.isfinite(a.max_usd) or a.max_usd <= 0):
        raise CannotStart("--max-usd must be finite and positive")
    if getattr(a, "timeout", 1) <= 0:
        raise CannotStart("--timeout must be positive")
    if a.command in ("make", "judge", "triggers") and not shutil.which("claude"):
        raise CannotStart("the claude command is not on PATH")
    return a.run(a)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CannotStart as e:
        print(f"tastetest.py: {e}", file=sys.stderr)
        sys.exit(2)
