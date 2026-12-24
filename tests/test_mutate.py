import json
import os
import shutil
import signal
import subprocess
import sys
import time

from helpers import ENV, REPO, InTempRepo

SCRIPT = "skills/samesame/scripts/mutate.py"
PY = sys.executable


class Mutate(InTempRepo):
    def mutations(self, *items):
        self.write("m.json", json.dumps([dict(zip(("name", "file", "find", "replace"), i)) for i in items]))

    def start(self, *command):
        return subprocess.Popen([PY, str(REPO / SCRIPT), "m.json", "--", *command], cwd=self.root, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(self, check):
        for _ in range(200):
            if check():
                return
            time.sleep(0.05)
        self.fail("timed out waiting")

    def slow_setup(self):
        """A test command that passes at once on the original and hangs on the mutation."""
        target = self.write("a.txt", "committed\n")
        self.commit()
        target.write_text("committed\nnot committed: one\n")
        self.mutations(("m", "a.txt", "one", "two"))
        hang = "import time,sys; t=open('a.txt').read(); 'two' in t and (open('started','w').close(), time.sleep(60))"
        return target, (PY, "-c", hang)

    def test_example_tells_guards_from_rubber_stamps(self):
        shutil.copytree(REPO / "examples/samesame", self.root, dirs_exist_ok=True)
        before = (self.root / "shop/pricing.py").read_bytes()
        good = self.run_script(SCRIPT, "mutations.json", "--", PY, "-m", "unittest", "tests.test_guards")
        weak = self.run_script(SCRIPT, "mutations.json", "--", PY, "-m", "unittest", "tests.test_rubber_stamp")
        self.assertEqual((good.returncode, weak.returncode), (0, 1))
        self.assertIn("4 of 4 caught", good.stdout)
        self.assertIn("0 of 4 caught", weak.stdout)
        self.assertEqual((self.root / "shop/pricing.py").read_bytes(), before)

    def test_uncommitted_work_and_line_endings_survive(self):
        target = self.write("a.txt", "")
        self.commit()
        target.write_bytes(b"limit = 1\r\nnot committed \xff\r\n")
        target.chmod(0o755)
        status = self.git("status", "--porcelain", "a.txt")
        self.mutations(("m", "a.txt", "limit = 1", "limit = 2"))
        self.assertEqual(self.run_script(SCRIPT, "m.json", "--", "true").returncode, 1)
        self.assertEqual(target.read_bytes(), b"limit = 1\r\nnot committed \xff\r\n")
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.git("status", "--porcelain", "a.txt"), status)

    def test_signal_restores_and_stops_the_tests(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig):
                (self.root / "started").unlink(missing_ok=True)
                shutil.rmtree(self.root / ".git")
                self.git("init", "-q")
                target, command = self.slow_setup()
                run = self.start(*command)
                self.wait_for((self.root / "started").exists)
                self.assertIn("two", target.read_text())
                began = time.time()
                run.send_signal(sig)
                run.wait(timeout=20)
                self.assertEqual(run.returncode, 128 + sig)
                self.assertLess(time.time() - began, 10)
                self.assertEqual(target.read_text(), "committed\nnot committed: one\n")

    def killed_midway(self):
        target, command = self.slow_setup()
        run = self.start(*command)
        self.wait_for((self.root / "started").exists)
        run.kill()  # SIGKILL: no cleanup code can run
        run.wait()
        self.assertIn("two", target.read_text())
        return target

    def test_sigkill_is_repaired_by_restore(self):
        target = self.killed_midway()
        self.assertEqual(self.run_script(SCRIPT, "--restore").returncode, 0)
        self.assertEqual(target.read_text(), "committed\nnot committed: one\n")
        self.assertIn("Nothing to restore", self.run_script(SCRIPT, "--restore").stdout)

    def test_sigkill_is_repaired_by_the_next_run(self):
        target = self.killed_midway()
        self.assertIn("Restored", self.run_script(SCRIPT, "m.json", "--", "true").stdout)
        self.assertEqual(target.read_text(), "committed\nnot committed: one\n")

    def test_restore_does_not_overwrite_later_edits(self):
        target = self.killed_midway()
        target.write_text("edited since\n")
        run = self.run_script(SCRIPT, "--restore")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(target.read_text(), "edited since\n")
        self.assertEqual((self.root / ".git/samesame/original").read_text(), "committed\nnot committed: one\n")

    def test_same_size_python_mutation_is_not_hidden_by_bytecode(self):
        self.write("mod.py", "LIMIT = 1\n")
        self.write("check.py", "import mod; assert mod.LIMIT == 1\n")
        self.mutations(("m", "mod.py", "1", "2"))
        # A test command that ignores PYTHONDONTWRITEBYTECODE leaves a .pyc behind on every run.
        run = self.run_script(SCRIPT, "m.json", "--", "sh", "-c", f"unset PYTHONDONTWRITEBYTECODE; {PY} check.py")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(subprocess.run([PY, "check.py"], cwd=self.root).returncode, 0)

    def test_hanging_mutation_counts_as_caught(self):
        _, command = self.slow_setup()
        run = self.run_script(SCRIPT, "m.json", "--timeout", "2", "--", *command)
        self.assertIn("caught (timed out)", run.stdout)

    def test_refuses_runs_that_would_prove_nothing(self):
        target = self.write("a.py", "x = 1\nx = 1\ny = 2\n")
        outside = self.root.parent / "outside.txt"
        outside.write_text("y")
        cases = {
            "tests already fail": (("m", "a.py", "y = 2", "y = 3"), "false", "must pass before"),
            "find is ambiguous": (("m", "a.py", "x = 1", "x = 2"), "true", "occurs 2 times"),
            "find is missing": (("m", "a.py", "z", "q"), "true", "occurs 0 times"),
            "nothing changes": (("m", "a.py", "y = 2", "y = 2"), "true", "are the same"),
            "syntax error": (("m", "a.py", "y = 2", "y = ("), "true", "not valid Python"),
            "outside the repo": (("m", "../outside.txt", "y", "n"), "true", "not a file in this repository"),
        }
        for label, (mutation, command, message) in cases.items():
            with self.subTest(label):
                self.mutations(mutation)
                run = self.run_script(SCRIPT, "m.json", "--", command)
                self.assertEqual(run.returncode, 2)
                self.assertIn(message, run.stderr)
                self.assertEqual(target.read_text(), "x = 1\nx = 1\ny = 2\n")

    def test_two_runs_do_not_overlap(self):
        target, command = self.slow_setup()
        first = self.start(*command)
        self.wait_for((self.root / "started").exists)
        second = self.run_script(SCRIPT, "--restore")
        self.assertEqual(second.returncode, 2)
        self.assertIn("another mutate.py", second.stderr)
        first.terminate()
        first.wait(timeout=20)
        self.assertIn("one", target.read_text())

    def test_strict_json_mixed_results(self):
        target = self.write("a.txt", "original")
        self.mutations(*[(v, "a.txt", "original", v) for v in ("pass", "fail", "kill")])
        command = """import os, signal
print('runner log', flush=True)
value = open('a.txt').read()
if value == 'kill':
    os.kill(os.getpid(), signal.SIGTERM)
raise SystemExit(int(value == 'fail'))
"""
        run = self.run_script(SCRIPT, "m.json", "--strict", "--json", "--", PY, "-c", command)
        self.assertEqual(run.returncode, 2, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["counts"], {"caught": 1, "survived": 1, "inconclusive": 1})
        self.assertEqual([r["returncode"] for r in report["results"]], [0, 1, -signal.SIGTERM])
        self.assertEqual(run.stderr.count("runner log"), 4)
        self.assertEqual(target.read_text(), "original")

    def test_strict_timeout(self):
        target, command = self.slow_setup()
        run = self.run_script(SCRIPT, "m.json", "--timeout", "1", "--strict", "--", *command)
        self.assertEqual(run.returncode, 2)
        self.assertIn("inconclusive (timed out)", run.stdout)
        self.assertIn("0 of 1 caught", run.stdout)
        self.assertIn("one", target.read_text())

    def test_invalid_timeout(self):
        for value in ("0", "-1", "nan", "inf"):
            run = self.run_script(SCRIPT, "m.json", "--timeout", value, "--", "true")
            self.assertEqual(run.returncode, 2)
            self.assertIn("finite and positive", run.stderr)

    def test_only_filters_before_loading_files(self):
        self.write("a.txt", "one")
        self.mutations(("Discount rounds up", "a.txt", "one", "two"),
                       ("shipping", "missing.txt", "a", "b"))
        run = self.run_script(SCRIPT, "m.json", "--only", "discount", "--json", "--", "true")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual([r["name"] for r in json.loads(run.stdout)["results"]], ["Discount rounds up"])
        run = self.run_script(SCRIPT, "m.json", "--only", "tax", "--", "touch", "started")
        self.assertEqual(run.returncode, 2)
        self.assertFalse((self.root / "started").exists())

    def test_report_comparison_catches_equal_total_regressions(self):
        target = self.write("a.txt", "one")
        self.mutations(("a", "a.txt", "one", "two"), ("b", "a.txt", "one", "three"))
        def report(name, rejected):
            self.write("test.py", f"assert open('a.txt').read() != {rejected!r}")
            run = self.run_script(SCRIPT, "m.json", "--json", "--", PY, "test.py")
            self.assertEqual(run.returncode, 1, run.stderr)
            self.write(name, run.stdout)
        report("before", "two")
        report("after", "three")
        run = self.run_script(SCRIPT, "--compare", "before", "after")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("1 newly caught, 1 lost", run.stdout)
        self.assertIn("a.txt / a: caught -> survived", run.stdout)
        data = json.loads((self.root / "after").read_text())
        data["results"][0]["returncode"] = None
        data["results"][0]["outcome"] = "caught"  # compatibility mode
        data["counts"].update(caught=2, survived=0)
        self.write("hang", json.dumps(data))
        run = self.run_script(SCRIPT, "--compare", "before", "hang")
        self.assertEqual(run.returncode, 2)
        self.assertIn("1 inconclusive", run.stdout)
        target.write_text("one!")
        self.mutations(("a", "a.txt", "one", "two"), ("b", "a.txt", "one", "three"))
        current = self.run_script(SCRIPT, "m.json", "--json", "--", PY, "test.py")
        self.write("changed", current.stdout)
        self.assertIn("target contents differ", self.run_script(SCRIPT, "--compare", "before", "changed").stderr)

    def test_runner_errors_never_count_as_gains(self):
        target = self.write("exit.txt", "0")
        self.mutations(*[(f"exit {n}", "exit.txt", "0", str(n)) for n in (1, 2, 5, 127)])
        args = ("--json", "--", PY, "-c", "raise SystemExit(int(open('exit.txt').read()))")
        compat = self.run_script(SCRIPT, "m.json", *args)
        self.assertEqual(compat.returncode, 0, compat.stderr)
        self.assertEqual(json.loads(compat.stdout)["counts"]["caught"], 4)
        strict = self.run_script(SCRIPT, "m.json", "--strict", *args)
        self.assertEqual(strict.returncode, 2, strict.stderr)
        self.assertEqual(json.loads(strict.stdout)["counts"],
                         {"caught": 1, "survived": 0, "inconclusive": 3})
        self.assertEqual(target.read_text(), "0")
        before = json.loads(compat.stdout)
        for row in before["results"]:
            row.update(returncode=0, outcome="survived")
        before["counts"].update(caught=0, survived=4)
        self.write("start.json", json.dumps(before))
        for result in (strict, compat):
            self.write("end.json", result.stdout)
            report = self.run_script(SCRIPT, "--compare", "start.json", "end.json")
            self.assertEqual(report.returncode, 2, report.stderr)
            self.assertIn("1 newly caught, 0 lost, 3 inconclusive", report.stdout)

    def test_identical_edits_count_once_and_inconsistent_reports_are_rejected(self):
        self.write("a.txt", "price=10")
        self.mutations(("first", "a.txt", "10", "20"), ("second", "./a.txt", "price=10", "price=20"))
        run = self.run_script(SCRIPT, "m.json", "--strict", "--json", "--", PY, "-c",
                              "assert open('a.txt').read() == 'price=10'")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("same change", run.stderr)
        self.write("good", run.stdout)
        data = json.loads(run.stdout)
        self.assertEqual(data["counts"]["caught"], 1)
        row = data["results"][0]
        for error, patch in (
            ("duplicate mutation", {"results": [row, dict(row, name="alias")]}),
            ("counts disagree", {"counts": dict(data["counts"], caught=2)}),
            ("outcome disagrees", {"results": [dict(row, returncode=0)]}),
        ):
            self.write("bad", json.dumps(data | patch))
            result = self.run_script(SCRIPT, "--compare", "good", "bad")
            self.assertEqual(result.returncode, 2)
            self.assertIn(error, result.stderr)

    def test_setup_recreating_original_is_inconclusive_even_on_exit_one(self):
        target = self.write("config.txt", "one")
        self.mutations(("regen", "config.txt", "one", "two"), ("error", "config.txt", "one", "three"))
        check = """from pathlib import Path
path = Path("config.txt")
old = path.read_text()
path.write_text("one")
raise SystemExit(int(old == "three"))
"""
        for mode in ([], ["--strict"]):
            run = self.run_script(SCRIPT, "m.json", *mode, "--json", "--", PY, "-c", check)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("original bytes returned", run.stderr)
            report = json.loads(run.stdout)
            self.assertEqual(report["counts"], {"caught": 0, "survived": 0, "inconclusive": 2})
            self.assertEqual([r["returncode"] for r in report["results"]], [0, 1])
            self.assertTrue(all(r["reset"] for r in report["results"]))
            self.write("report", run.stdout)
            audit = self.run_script(SCRIPT, "--compare", "report", "report")
            self.assertEqual(audit.returncode, 2)
            self.assertIn("2 inconclusive", audit.stdout)
        self.assertEqual(target.read_text(), "one")
        self.assertFalse((self.root / ".git/samesame/pending.json").exists())
