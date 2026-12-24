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
