import json
import sys

from helpers import InTempRepo, REPO

RUNNER = "skills/samesame/scripts/run_unittest.py"


class UnittestOutcomes(InTempRepo):
    def test_mutation_errors_and_assertions_are_distinct(self):
        source = self.write("app.py", "def total(): return 42\n")
        self.write("test_app.py", """import unittest
from app import total

class TestTotal(unittest.TestCase):
    def test_value(self):
        self.assertEqual(total(), 42)
""")
        self.write("changes.json", json.dumps([
            dict(name="value", file="app.py", find="42", replace="43"),
            dict(name="missing import", file="app.py", find="total", replace="subtotal"),
            dict(name="runtime error", file="app.py", find="42", replace="1 / 0"),
        ]))
        run = self.run_script("skills/samesame/scripts/mutate.py", "changes.json", "--strict",
                              "--json", "--", sys.executable, REPO / RUNNER, "test_app")
        self.assertEqual(run.returncode, 2, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual([r["returncode"] for r in report["results"]], [1, 2, 2])
        self.assertEqual(report["counts"], {"caught": 1, "survived": 0, "inconclusive": 2})
        self.assertEqual(source.read_text(), "def total(): return 42\n")

    def test_early_import_exit_is_not_a_detection_or_survival(self):
        source = self.write("config.py", "enabled = True\n")
        self.write("test_config.py", """import unittest
from config import enabled

if enabled is not True:
    raise SystemExit(enabled)

class TestConfig(unittest.TestCase):
    def test_loaded(self):
        self.assertTrue(enabled)
""")
        self.write("changes.json", json.dumps([
            dict(name=f"exit {code}", file="config.py", find="True", replace=str(code))
            for code in (1, 0)
        ]))
        run = self.run_script("skills/samesame/scripts/mutate.py", "changes.json", "--strict",
                              "--json", "--", sys.executable, REPO / RUNNER, "test_config")
        report = json.loads(run.stdout)
        self.assertEqual([r["returncode"] for r in report["results"]], [2, 2])
        self.assertEqual(report["counts"], {"caught": 0, "survived": 0, "inconclusive": 2})
        self.assertEqual(source.read_text(), "enabled = True\n")

    def test_empty_and_skipped_discovery_are_inconclusive(self):
        for body in ("", "@unittest.skip('disabled')\nclass T(unittest.TestCase):\n    def test_one(self): pass"):
            self.write("test_empty.py", "import unittest\n" + body)
            run = self.run_script(RUNNER, "discover", "-s", ".")
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("No passing tests", run.stderr)

    def test_valid_subtest_alongside_skipped_values(self):
        self.write("test_part.py", """import unittest
class TestPart(unittest.TestCase):
    def test_parts(self):
        for i in range(3):
            with self.subTest(i=i):
                if i:
                    self.skipTest("unavailable")
                self.assertEqual(i, 0)
""")
        run = self.run_script(RUNNER, "test_part")
        self.assertEqual(run.returncode, 0, run.stderr)
