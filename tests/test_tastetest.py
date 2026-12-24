import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import REPO, InTempRepo

SCRIPT = "skills/tastetest/scripts/tastetest.py"
CASES = {"cases": [{"id": i, "prompt": f"write {i}", "output": "out.md", "facts": ["f"]} for i in ("one", "two")]}


class Tastetest(InTempRepo):
    def setUp(self):
        super().setUp()
        self.temp = self.root.parent
        (self.temp / "bin").mkdir()
        shutil.copy(REPO / "tests/fake_claude.py", self.temp / "bin/claude")
        self.log = self.temp / "log.jsonl"
        self.log.touch()
        self.write("cases.json", json.dumps(CASES))

    def skill(self, word):
        self.write("skills/demo/SKILL.md", f"---\nname: demo\ndescription: d\n---\n{word}\n")

    def run_tool(self, *args, **env):
        path = f"{self.temp / 'bin'}{os.pathsep}{os.environ['PATH']}"
        return self.run_script(SCRIPT, *args, env={"PATH": path, "FAKE_LOG": str(self.log), **env})

    def make(self, out, word=None, *extra, **env):
        if word:
            self.skill(word)
        return self.run_tool("make", "--skill", "skills/demo", "--cases", "cases.json", "--out", self.temp / out, *extra, **env)

    def judge(self, **env):
        return self.run_tool("judge", self.temp / "old", self.temp / "new", "--cases", "cases.json", "--out", self.temp / "v.json", **env)

    def rows(self):
        return json.loads((self.temp / "v.json").read_text())["rows"]

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_unknown_cost_is_not_a_free_call(self):
        plain = self.run_tool("make", "--baseline", "--cases", "cases.json", "--out", self.temp / "old",
                              FAKE_COST="missing")
        self.assertIn("4 unpriced", plain.stdout)
        free = self.make("new", "GOOD", FAKE_COST="zero")
        self.assertNotIn("unpriced", free.stdout)
        self.assertIn("$0.00", free.stdout)
        judged = self.judge(FAKE_COST="missing", FAKE_JUDGE="miss_good_first")
        self.assertEqual(judged.returncode, 1, judged.stderr)
        self.assertIn("12 unpriced", judged.stdout)
        retry = self.run_tool("judge", self.temp / "old", self.temp / "new", "--cases", "cases.json",
                              "--retry", self.temp / "v.json", "--out", "retry.json")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertIn("$0.04 reported + 12 unpriced", retry.stdout)
        self.assertIn("4 unpriced", retry.stdout)
        offline = self.run_tool("show", "retry.json")
        self.assertIn("$0.04 reported + 12 unpriced", offline.stdout)

    def test_unpriced_trigger_runs_are_visible_offline(self):
        self.skill("GOOD")
        self.write("queries.json", json.dumps([dict(query="demo", should_trigger=True)]))
        run = self.run_tool("triggers", "--skill", "skills/demo", "--cases", "queries.json",
                            "--out", "tr", FAKE_COST="missing")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("2 unpriced", run.stdout)
        self.assertIn("2 unpriced", self.run_tool("show-triggers", "tr/triggers.json").stdout)

    def test_judge_budget_inherits_lower_caps_unless_explicit(self):
        self.make("old", "BAD", "--max-usd", "0.25")
        self.make("new", "GOOD", "--max-usd", "2")
        args = ["judge", self.temp / "old", self.temp / "new", "--cases", "cases.json"]
        for out, flags, expected, env in (
            ("first.json", [], "0.25", {}),
            ("partial.json", ["--max-usd", "0.1"], "0.1", {"FAKE_JUDGE": "miss_good_first"}),
            ("retry.json", ["--retry", "partial.json"], "0.1", {}),
            ("explicit.json", ["--max-usd", "0.5"], "0.5", {}),
        ):
            start = len(self.calls())
            run = self.run_tool(*args, "--out", out, *flags, **env)
            self.assertEqual(run.returncode, 1 if env else 0, run.stderr)
            calls = self.calls()[start:]
            self.assertTrue(calls, run.stderr)
            for call in calls:
                argv = call["args"]
                self.assertEqual(argv[argv.index("--max-budget-usd") + 1], expected)

    def test_plan_includes_retry_budget_offline(self):
        run = self.run_script(SCRIPT, "plan", "--cases", "cases.json", "--runs", "3",
                              "--only", "two", "--max-usd", "0.25", env={"PATH": ""})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("3 pairs, 6 generations, 6 verdicts", run.stdout)
        self.assertIn("12 calls without retries, up to 18", run.stdout)
        self.assertIn("$4.50", run.stdout)
        self.assertEqual(self.calls(), [])

    def test_invalid_rubric_never_reaches_generation_or_judging(self):
        for criteria in ([], ["correct"], None, {}, {" ": "OK?"}, {"correct": " "},
                         {"correct": 1}, {"problems": "Does it have issues?"}):
            with self.subTest(criteria=criteria):
                self.write("cases.json", json.dumps(CASES | {"criteria": criteria}))
                for run in (self.run_tool("plan", "--cases", "cases.json"),
                            self.make("out", "GOOD"), self.judge()):
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertIn("criteria", run.stderr)
        self.assertFalse((self.temp / "out").exists())
        self.assertEqual(self.calls(), [])

    def test_custom_rubric_survives_both_orders(self):
        criteria = {"correct": "Does it match the request?"}
        self.write("cases.json", json.dumps(CASES | {"criteria": criteria}))
        self.make("old", "BAD")
        self.make("new", "GOOD")
        judged = self.judge()
        self.assertEqual(judged.returncode, 0, judged.stderr)
        self.assertEqual(json.loads((self.temp / "v.json").read_text())["criteria"], criteria)

    def test_invalid_budgets_and_reserved_outputs_never_start(self):
        for value in ("nan", "inf", "-1", "0"):
            run = self.make("out", "GOOD", "--max-usd", value)
            self.assertEqual(run.returncode, 2)
        for name in ("info.json", "INFO.JSON", "log.jsonl", "..", ""):
            self.write("cases.json", json.dumps({"cases": [CASES["cases"][0] | {"output": name}]}))
            self.assertEqual(self.make("out", "GOOD").returncode, 2)
        self.assertFalse((self.temp / "out").exists())
        self.assertEqual(self.calls(), [])

    def test_baseline_uses_no_skill_and_reports_incremental_value(self):
        run = self.run_tool("make", "--baseline", "--cases", "cases.json", "--out", self.temp / "old")
        self.assertEqual(run.returncode, 0, run.stderr)
        for call in self.calls():
            self.assertEqual(call["files"], [])
            self.assertNotIn("skill", call["prompt"].lower())
            for flag in ("--tools", "--allowedTools"):
                self.assertEqual(call["args"][call["args"].index(flag) + 1], "Read,Write,Edit,Glob,Grep")
        self.make("new", "GOOD")
        run = self.judge()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("correct +3.00", run.stdout)
        self.assertIn("$0.040 -> $0.040", run.stdout)
        self.assertIn("4 new", run.stdout)
        self.assertIn("Old = no skill", self.run_tool("show", self.temp / "v.json").stdout)
        for call in self.calls()[-8:]:
            self.assertNotIn("baseline", call["prompt"])

    def test_baseline_skips_unused_skill_and_missing_artifacts(self):
        self.run_tool("make", "--baseline", "--cases", "cases.json", "--out", self.temp / "old")
        self.make("new", "GOOD")
        path = self.temp / "new/one-1/info.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"used_skill": False}))
        (self.temp / "old/two-2/out.md").unlink()
        run = self.judge()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("skill invocation", run.stdout)
        self.assertIn("output files changed", run.stdout)
        self.assertIn("including skipped runs): $0.08", run.stdout)
        self.assertIn("$0.020 -> $0.020", run.stdout)
        self.assertEqual(len(self.rows()), 4)

    def test_the_better_version_wins_wherever_it_sits(self):
        for old, new, winner in (("BAD", "GOOD", "new"), ("GOOD", "BAD", "old")):
            with self.subTest(winner):
                for d in ("old", "new"):
                    shutil.rmtree(self.temp / d, ignore_errors=True)
                (self.temp / "v.json").unlink(missing_ok=True)
                self.make("old", old)
                self.make("new", new)
                run = self.judge()
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                rows = self.rows()
                self.assertEqual([r["winner"] for r in rows], [winner] * 8)
                self.assertEqual(sorted(r["A"] for r in rows), ["new"] * 4 + ["old"] * 4)
                self.assertIn("Same verdict after swapping sides: 4 of 4", run.stdout)
                self.assertEqual("went down" in run.stdout, winner == "old")

    def test_judge_reserves_output_and_rejects_accidental_self_comparison(self):
        self.make("old", "BAD", "--runs", "1")
        self.make("new", "GOOD", "--runs", "1")
        start = len(self.calls())
        old, new = self.temp / "old", self.temp / "new"
        alias = self.root / "alias"
        alias.symlink_to(old, target_is_directory=True)
        existing = self.write("saved", "keep")
        (self.root / "link").symlink_to("absent")
        for other, out in ((alias, "unused"), (new, "saved"), (new, "saved/v.json"), (new, "link")):
            run = self.run_tool("judge", old, other, "--cases", "cases.json", "--out", out)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertNotIn("Traceback", run.stderr)
        self.assertEqual(len(self.calls()), start)
        self.assertEqual(existing.read_text(), "keep")
        self.assertFalse((self.root / "absent").exists())
        run = self.run_tool("judge", old, new, "--cases", "cases.json", "--out", "nested/reports/v.json")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(json.loads((self.root / "nested/reports/v.json").read_text())["rows"]), 4)

    def test_retry_from_first_saved_verdict(self):
        self.make("old", "BAD", "--runs", "1")
        self.make("new", "GOOD", "--runs", "1")
        # Save the exact report available at the first progress message.
        wrapper = self.write("capture.py", """import builtins, runpy, shutil, sys
from pathlib import Path
original = print
def capture(*args, **kwargs):
    if kwargs.get("flush") and not Path("first.json").exists():
        shutil.copyfile("live.json", "first.json")
    original(*args, **kwargs)
builtins.print = capture
runpy.run_path(sys.argv.pop(1), run_name="__main__")
""")
        args = ["judge", self.temp / "old", self.temp / "new", "--cases", "cases.json"]
        env = {"PATH": f"{self.temp / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(self.log)}
        live = self.run_script(wrapper, REPO / SCRIPT, *args, "--out", "live.json", env=env)
        self.assertEqual(live.returncode, 0, live.stderr)
        partial = self.run_tool("show", "first.json")
        self.assertEqual(partial.returncode, 1, partial.stderr)
        self.assertIn("1 of 4 verdicts", partial.stdout)
        self.assertIn("Unfinished checkpoint", partial.stdout)
        start = len(self.calls())
        retry = self.run_tool(*args, "--retry", "first.json", "--out", "retry.json")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(len(self.calls()) - start, 3)
        self.assertIn("Costs may exclude", retry.stdout)
        self.assertIn("4 of 4 verdicts, $0.04", retry.stdout)

    def test_judge_is_not_told_which_is_which(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        self.judge()
        for call in self.calls()[-8:]:
            self.assertEqual(call["files"], ["A/out.md", "B/out.md"])
            self.assertNotIn("new", call["prompt"].split("## Request")[1].lower())
            self.assertNotIn("demo", call["prompt"])

    def test_uneven_complete_pairs_can_reverse_the_apparent_gain(self):
        rows = []
        for case, count, old, new in (("routine", 3, 2, 4), ("critical", 3, 5, 2)):
            for i in range(count):
                for a, b in (("old", "new"), ("new", "old")):
                    scores = {"old": old, "new": new}
                    winner = "new" if new > old else "old"
                    verdict = dict(A=dict(correct=scores[a]), B=dict(correct=scores[b]),
                                   winner="A" if a == winner else "B")
                    rows.append(dict(name=f"{case}-{i}", case=case, A=a, B=b, winner=winner,
                                     usd=0, verdict=verdict))
        data = dict(criteria=dict(correct="Correct?"), rows=rows, skipped=[])
        self.write("trial.json", json.dumps(data))
        self.assertNotIn("Uneven", self.run_tool("show", "trial.json").stdout)
        for row in rows[-4::2]:
            row.update(verdict=None, winner=None)
        self.write("trial.json", json.dumps(data))
        run = self.run_tool("show", "trial.json")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("routine=3, critical=1", run.stdout)
        self.assertIn("correct: +0.75 vs -0.50 (direction reverses)", run.stdout)
        self.assertEqual(self.calls(), [])

    def test_review_reads_saved_pairs_offline(self):
        path = REPO / "examples/tastetest/results/verdicts.json"
        run = self.run_tool("show", path, "--review")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("1 old, 1 tie, 1 new, 3 split, 0 incomplete", run.stdout)
        self.assertIn("breaking-1 (split, lower correct score)", run.stdout)
        self.assertIn("New: Leaves out the parser split", run.stdout)
        self.assertNotIn("New: The 'Internal changes' section", run.stdout)
        self.assertEqual(self.calls(), [])

    def test_saved_labels_and_scores_are_checked_offline(self):
        path = REPO / "examples/tastetest/results/verdicts.json"
        data = json.loads(path.read_text())
        row = data["rows"][0]
        row["winner"] = "old" if row["winner"] == "new" else "new"
        self.write("conflict.json", json.dumps(data))
        run = self.run_tool("show", "conflict.json")
        self.assertEqual(run.returncode, 2)
        self.assertIn("conflicts with A/B labels", run.stderr)
        self.assertNotIn("| Case |", run.stdout)
        for bad in (True, 2.9, 0, 6, "4.5"):
            row["verdict"]["A"]["correct"] = bad
            self.write("bad.json", json.dumps(data))
            run = self.run_tool("show", "bad.json")
            self.assertEqual(run.returncode, 2)
            self.assertIn("A.correct", run.stderr)
        self.assertEqual(self.calls(), [])

    def test_tie_rule_deviation_is_visible_without_changing_votes(self):
        data = json.loads((REPO / "examples/tastetest/results/verdicts.json").read_text())
        data["rows"] = data["rows"][:2]
        for row in data["rows"]:
            v = row["verdict"]
            v["A"] = dict(v["B"])
            v["winner"] = "A" if row["A"] == "new" else "B"
            row["winner"] = "new"
        saved = self.write("review.json", json.dumps(data))
        run = self.run_tool("show", "review.json")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.count("scores meet the tie rule"), 2)
        self.assertIn("1 new, 0 split", run.stdout)
        self.assertEqual(json.loads(saved.read_text()), data)
        self.assertEqual(self.calls(), [])

    def test_incomplete_pair_is_never_a_win(self):
        data = json.loads((REPO / "examples/tastetest/results/verdicts.json").read_text())
        data["rows"] = data["rows"][:2]
        for row in reversed(data["rows"]):
            row.update(verdict=None, winner=None)
            self.write("partial.json", json.dumps(data))
            run = self.run_tool("show", "partial.json", "--review")
            self.assertEqual(run.returncode, 1)
            self.assertIn("0 old, 0 tie, 0 new, 0 split, 1 incomplete", run.stdout)
            self.assertIn("breaking-1 (incomplete", run.stdout)

    def test_incomplete_pairs_cannot_hide_a_regression(self):
        data = json.loads((REPO / "examples/tastetest/results/verdicts.json").read_text())
        data["rows"] = data["rows"][:4]
        for i, r in enumerate(data["rows"]):
            r["usd"] = 0.01
            for side in ("A", "B"):
                r["verdict"][side]["correct"] = 3 if r[side] == "old" else (2 if i < 2 else 5)
        for mode in ("missing", "same order"):
            with self.subTest(mode):
                last = data["rows"][2].copy()
                if mode == "missing":
                    last.update(verdict=None, winner=None)
                data["rows"][3] = last
                self.write("partial.json", json.dumps(data))
                run = self.run_tool("show", "partial.json")
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn("$0.04", run.stdout)
                self.assertIn("3.0 -> 2.0", run.stdout)
                self.assertIn("went down", run.stdout)
                self.assertIn("1 incomplete", run.stdout)

    def test_skill_comparison_requires_actual_invocation(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        path = self.temp / "old/one-1/info.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"used_skill": False}))
        run = self.judge()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("skill invocation", run.stdout)
        self.assertEqual(len(self.rows()), 6)

    def test_position_bias_is_visible(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        run = self.judge(FAKE_JUDGE="first")
        self.assertIn("Same verdict after swapping sides: 0 of 4", run.stdout)

    def test_ref_reads_the_committed_version_without_the_answers(self):
        self.write("skills/demo/evals/answers.json", "secret")
        self.skill("GOOD")
        self.commit()
        self.skill("BAD")
        self.make("old", None, "--ref", "HEAD")
        self.make("new", None)
        self.assertEqual((self.temp / "old/one-1/out.md").read_text(), "GOOD")
        self.assertEqual((self.temp / "new/one-1/out.md").read_text(), "BAD")
        self.assertFalse([c for c in self.calls() if any("evals" in f for f in c["files"])])

    def test_no_file_is_a_loss_but_a_broken_run_is_skipped(self):
        self.make("old", "SILENT")
        self.make("new", "GOOD")
        self.assertEqual(self.judge().returncode, 0)
        self.assertEqual({r["winner"] for r in self.rows()}, {"new"})
        shutil.rmtree(self.temp / "old")
        (self.temp / "v.json").unlink()
        self.assertEqual(self.make("old", "CRASH").returncode, 1)
        run = self.judge()
        self.assertEqual(run.returncode, 2)
        self.assertIn("a run failed", run.stderr)

    def test_unfair_comparisons_are_refused(self):
        self.make("old", "BAD")
        self.make("new", "GOOD", FAKE_MODEL="fake-2")
        self.assertIn("use one model", self.judge().stderr)
        shutil.rmtree(self.temp / "new")
        changed = json.loads(json.dumps(CASES))
        changed["cases"][0]["prompt"] = "something else"
        self.write("cases.json", json.dumps(changed))
        self.make("new", "GOOD")
        self.assertIn("not made from this version", self.judge().stderr)

    def test_retry_only_missing_orders_and_accumulate_costs(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        self.assertEqual(self.judge(FAKE_JUDGE="miss_good_first").returncode, 1)
        original = (self.temp / "v.json").read_bytes()
        prior = self.rows()
        calls = len(self.calls())
        run = self.run_tool("judge", self.temp / "old", self.temp / "new", "--cases", "cases.json",
                            "--retry", self.temp / "v.json", "--out", "retry.json")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Reusing 4 verdicts", run.stdout)
        self.assertEqual(len(self.calls()) - calls, 4)
        self.assertEqual((self.temp / "v.json").read_bytes(), original)
        rows = json.loads((self.root / "retry.json").read_text())["rows"]
        self.assertAlmostEqual(sum(r["usd"] for r in rows), 0.16)
        self.assertEqual(len(rows), 8)
        for row in prior:
            if row["verdict"]:
                self.assertIn(row, rows)

    def test_same_size_output_edit_excluded_before_first_judgment(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        (self.temp / "new/one-1/out.md").write_bytes(b"FAKE")
        calls = len(self.calls())
        run = self.judge()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("one-1: output files changed", run.stdout)
        self.assertEqual(len(self.calls()) - calls, 6)
        self.assertFalse(any(r["name"] == "one-1" for r in self.rows()))

    def test_legacy_outputs_can_still_be_compared(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        path = self.temp / "old/one-1/info.json"
        info = json.loads(path.read_text())
        del info["output_sha256"]
        path.write_text(json.dumps(info))
        run = self.judge()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("checked for presence only", run.stdout)
        self.assertEqual(len(self.rows()), 8)

    def test_changed_document_cannot_reuse_verdicts(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        self.judge(FAKE_JUDGE="mumble")
        calls = len(self.calls())
        (self.temp / "new/one-1/out.md").write_text("GOOD but changed")
        run = self.run_tool("judge", self.temp / "old", self.temp / "new", "--cases", "cases.json",
                            "--retry", self.temp / "v.json", "--out", "retry.json")
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("trial inputs changed", run.stderr)
        self.assertEqual(len(self.calls()), calls)
        self.assertFalse((self.root / "retry.json").exists())

    def test_unreadable_verdicts_are_reported(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        run = self.judge(FAKE_JUDGE="mumble")
        self.assertEqual(run.returncode, 1)
        self.assertIn("0 of 8 verdicts", run.stdout)

    def test_scores_written_as_strings_are_read(self):
        self.make("old", "BAD")
        self.make("new", "GOOD")
        run = self.judge(FAKE_JUDGE="strings")
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(self.rows()[0]["verdict"]["A"]["fit"] in (2, 5), True)

    def test_results_are_never_overwritten(self):
        self.make("old", "BAD")
        self.assertIn("choose a new --out", self.make("old", "GOOD").stderr)
        self.assertEqual((self.temp / "old/one-1/out.md").read_text(), "BAD")

    def test_triggers(self):
        self.skill("GOOD")
        self.write("rivals/other/SKILL.md", "---\nname: other\ndescription: o\n---\n")
        self.write("t.json", json.dumps([
            {"query": "please demo this", "should_trigger": True},
            {"query": "unrelated", "should_trigger": False},
            {"query": "missed", "should_trigger": True},
        ]))
        run = self.run_tool("triggers", "--skill", "skills/demo", "--cases", "t.json", "--rivals", "rivals", "--out", self.temp / "t")
        self.assertIn("2 of 3 right", run.stdout, run.stderr)
        self.assertIn(".claude/skills/other/SKILL.md", self.calls()[0]["files"])

    def test_trigger_audit_recomputes_ties_and_failed_attempts_offline(self):
        rows = [
            dict(query="negative", should_trigger=False, fired=1, runs=2, right=True),
            dict(query="positive", should_trigger=True, fired=1, runs=2, right=False),
            dict(query="failed", should_trigger=False, fired=0, runs=1, attempts=2),
            dict(query="missing", should_trigger=True, fired=0, runs=0, attempts=2),
        ]
        self.write("saved.json", json.dumps(rows))
        run = self.run_tool("show-triggers", "saved.json")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("0 of 4 right, 2 split, 2 incomplete", run.stdout)
        self.assertIn("1/3 unexpected activations", run.stdout)
        self.assertIn("1/2 missed", run.stdout)
        self.assertIn("failures unknown", run.stdout)
        self.assertEqual(self.calls(), [])

    def test_trigger_budget_and_label_conflicts_before_calls(self):
        self.skill("GOOD")
        cases = [dict(query="demo", should_trigger=True), dict(query="Demo", should_trigger=False)]
        self.write("q.json", json.dumps(cases))
        plan = ("plan", "--triggers", "--cases", "q.json", "--runs", "3", "--max-usd", "0.25")
        run = self.run_script(SCRIPT, *plan, env={"PATH": ""})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("6 trigger calls", run.stdout)
        self.assertIn("$1.50", run.stdout)
        self.assertEqual(self.run_tool(*plan, "--only", "one").returncode, 2)
        cases[1]["query"] = "demo"
        self.write("q.json", json.dumps(cases))
        for run in (self.run_tool(*plan), self.run_tool("triggers", "--skill", "skills/demo",
                                                       "--cases", "q.json", "--out", "tr")):
            self.assertEqual(run.returncode, 2)
            self.assertIn("rows 1 and 2", run.stderr)
        self.assertFalse((self.root / "tr").exists())
        self.assertEqual(self.calls(), [])
        self.write("legacy.json", json.dumps([dict(c, runs=1, fired=1, usd=0.1) for c in cases]))
        audit = self.run_tool("show-triggers", "legacy.json")
        self.assertEqual(audit.returncode, 2)
        self.assertIn("$0.20", audit.stdout)
        self.assertNotIn("right", audit.stdout)

    def test_bad_trigger_cases_never_spend_money(self):
        for cases in ([], [{"query": "demo", "should_trigger": "false"}]):
            self.write("bad.json", json.dumps(cases))
            run = self.run_tool("triggers", "--skill", "skills/demo", "--cases", "bad.json", "--out", "bad")
            self.assertEqual(run.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_trigger_miss_and_false_positive_are_advisory(self):
        self.skill("GOOD")
        self.write("t.json", json.dumps([dict(query="demo", should_trigger=False),
                                         dict(query="unrelated", should_trigger=True)]))
        run = self.run_tool("triggers", "--skill", "skills/demo", "--cases", "t.json", "--out", "t")
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = json.loads((self.root / "t/triggers.json").read_text())
        self.assertEqual([r["status"] for r in rows], ["false positive", "miss"])
        self.assertIn("Reported cost: $0.04", run.stdout)
        self.assertIn("2/2 unexpected activations", run.stdout)

    def test_screenshots(self):
        page = self.write("page.html", "<!doctype html><meta charset=utf-8><p>hello")
        run = subprocess.run(["node", REPO / "skills/tastetest/scripts/shoot.mjs", page, self.temp / "shots"], capture_output=True, text=True)
        if "Chrome not found" in run.stderr or "Node 22" in run.stderr:
            self.skipTest(run.stderr.strip())
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual({p.name for p in Path(self.temp / "shots").iterdir()}, {f"{v}-{n}.png" for v in ("light", "dark", "phone") for n in ("first", "1")})


if __name__ == "__main__":
    unittest.main()
