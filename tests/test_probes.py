import json
import shutil
import sys

from helpers import InTempRepo, REPO


SCRIPT = "skills/samesame/scripts/probes.py"
MUTATE = "skills/samesame/scripts/mutate.py"


class Probes(InTempRepo):
    def test_each_change_only_flips_the_selected_value(self):
        for op in ("<", "<=", ">", ">=", "==", "!="):
            original = f"n {op} 3"
            self.write("fee.py", f"def fee(n): return {original}\n")
            run = self.run_script(SCRIPT, "fee.py", original, "--at", -1, 0, 3, 5, 5)
            self.assertEqual(run.returncode, 0, run.stderr)
            changes = json.loads(run.stdout)
            self.assertEqual(len(changes), 4)
            for change, selected in zip(changes, (-1, 0, 3, 5)):
                for n in range(-2, 7):
                    scope = {"n": n, "__builtins__": {}}
                    self.assertEqual(eval(change["replace"], scope) != eval(original, scope), n == selected)

    def test_shop_exposes_unchecked_values_and_restores_source(self):
        shutil.copytree(REPO / "examples/samesame", self.root, dirs_exist_ok=True)
        source = self.root / "shop/pricing.py"
        before = source.read_bytes()
        run = self.run_script(SCRIPT, "shop/pricing.py", "goods >= FREE_SHIPPING_FROM",
                              "--at", 1, 4999, 5000, 5001, 10000)
        self.write("probes.json", run.stdout)
        result = self.run_script(MUTATE, "probes.json", "--strict", "--json", "--",
                                 sys.executable, "-m", "unittest", "tests.test_guards")
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = json.loads(result.stdout)["results"]
        self.assertEqual([r["outcome"] for r in rows], ["survived", "caught", "caught", "survived", "survived"])
        improved = self.run_script(MUTATE, "probes.json", "--strict", "--json", "--",
                                   sys.executable, "-m", "unittest", "tests.test_guards", "tests.test_boundaries")
        self.assertEqual(improved.returncode, 0, improved.stderr)
        self.assertEqual(json.loads(improved.stdout)["counts"]["caught"], 5)
        self.assertEqual(source.read_bytes(), before)

    def test_ambiguous_or_side_effecting_expressions_are_not_rewritten(self):
        for text, expr in (("# n > 1", "n > 1"), ("n > 1 or n > 1", "n > 1"),
                           ("next(xs) > 1", "next(xs) > 1"), ("n < limit()", "n < limit()"),
                           ("1 < n < 5", "1 < n < 5")):
            self.write("fee.py", text)
            run = self.run_script(SCRIPT, "fee.py", expr, "--at", 1)
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertEqual(run.stdout, "")

    def test_one_flag_can_hide_missing_boundary_coverage_for_the_other(self):
        self.write("fee.py", "def free(n, *, member=False): return n >= 40\n")
        self.write("check.py", "from fee import free\nassert free(40)\n")
        for extra, expected in (([], ["caught"]), (["--split-by", "member"], ["caught", "survived"])):
            run = self.run_script(SCRIPT, "fee.py", "n >= 40", "--at", 40, *extra)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.write("changes.json", run.stdout)
            result = self.run_script(MUTATE, "changes.json", "--strict", "--json", "--", sys.executable, "check.py")
            rows = json.loads(result.stdout)["results"]
            self.assertEqual([r["outcome"] for r in rows], expected)
        self.assertIn("member=True", rows[1]["name"])
        for name in ("n", "missing", "member()"):
            run = self.run_script(SCRIPT, "fee.py", "n >= 40", "--at", 40, "--split-by", name)
            self.assertEqual(run.returncode, 2)

    def test_flag_probes_only_flip_the_selected_boolean_and_value(self):
        self.write("fee.py", "def free(n, member): return n >= 40\n")
        run = self.run_script(SCRIPT, "fee.py", "n >= 40", "--at", 39, 40, "--split-by", "member")
        for change, pair in zip(json.loads(run.stdout), [(39, False), (39, True), (40, False), (40, True)], strict=True):
            for n in (38, 39, 40, 41):
                for member in (False, True, None):
                    actual = eval(change["replace"], {"n": n, "member": member, "__builtins__": {}})
                    self.assertEqual(actual != (n >= 40), (n, member) == pair)

    def test_signed_thresholds_and_separate_flag_scope(self):
        for threshold in ("-10", "+10"):
            condition = f"balance < {threshold}"
            self.write("fee.py", f"def late(balance, member=False): return {condition}\n")
            run = self.run_script(SCRIPT, "fee.py", condition, "--at", int(threshold), "--split-by", "member")
            self.assertEqual(run.returncode, 0, run.stderr)
            for flag, change in enumerate(json.loads(run.stdout)):
                for delta in (-1, 0, 1):
                    scope = {"balance": int(threshold) + delta, "member": bool(flag), "__builtins__": {}}
                    self.assertEqual(eval(change["replace"], scope) != eval(condition, scope), delta == 0)
        for source, expr, flag in (
            ("def late(n, limit=-10): return n < limit", "n < limit", "limit"),
            ("n = 0\ndef late(member, x=(n < 1)): return x", "n < 1", "member"),
            ("def late(n, member): return n < -True", "n < -True", "member"),
        ):
            self.write("fee.py", source)
            run = self.run_script(SCRIPT, "fee.py", expr, "--at", 0, "--split-by", flag)
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertEqual(run.stdout, "")
