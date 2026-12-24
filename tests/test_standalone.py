"""Exercise the copy-one-skill install path from an unrelated project."""
import json
import shutil
import subprocess
import sys

from helpers import InTempRepo, REPO


class Standalone(InTempRepo):
    def copy_skill(self, name):
        # Paths with spaces also exercise the command quoting in the usage examples.
        folder = self.root.parent / "user skills" / name
        shutil.copytree(REPO / "skills" / name, folder, ignore=shutil.ignore_patterns("__pycache__"))
        self.assertIn(f"\nname: {name}\n", (folder / "SKILL.md").read_text())
        return folder / "scripts"

    def test_handoff_detects_stale_checks_and_reports_new_detections(self):
        run = subprocess.run(["sh", REPO / "examples/handoff.sh"], cwd=self.root,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("1/2 checks passed", run.stdout)
        self.assertIn("pricing tests pass — stale", run.stdout)
        self.assertIn("4 newly caught, 0 lost", run.stdout)
        self.assertIn("2/2 checks passed", run.stdout)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_notdone_tracks_an_uncommitted_project(self):
        script = self.copy_skill("notdone") / "evidence.py"
        file = self.write("app.py", "x = 1\n")
        self.assertEqual(self.run_script(script, "init", "app", "syntax").returncode, 0)
        run = self.run_script(script, "run", "app", "1", "--", sys.executable, "-B", "app.py")
        self.assertEqual(run.returncode, 0, run.stderr)
        file.write_text("x = 2\n")
        self.assertIn("stale", self.run_script(script, "status", "app").stdout)

    def test_neveragain_installed_copy_survives_removing_the_plugin(self):
        scripts = self.copy_skill("neveragain")
        run = self.run_script(scripts / "guard.py", "install", "--local")
        self.assertEqual(run.returncode, 0, run.stderr)
        shutil.rmtree(scripts.parent)
        shutil.copy(REPO / "examples/neveragain/guards.json", self.root / ".claude/neveragain")
        check = self.run_script(self.root / ".claude/neveragain/guard.py", "check")
        self.assertIn("2 of 2", check.stdout, check.stderr)

    def test_samesame_can_mutate_and_check_a_move(self):
        scripts = self.copy_skill("samesame")
        self.write("old.py", "x = 1\n")
        self.commit()
        self.write("changes.json", json.dumps([dict(name="wrong value", file="old.py", find="1", replace="2")]))
        result = self.run_script(scripts / "mutate.py", "changes.json", "--",
                                 sys.executable, "-B", "-c", "import old; assert old.x == 1")
        self.assertIn("1 of 1 caught", result.stdout, result.stderr)
        (self.root / "changes.json").unlink()
        self.git("mv", "old.py", "new.py")
        check = self.run_script(scripts / "check_move.py", "HEAD", "--old", "old")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_tastetest_uses_the_bundled_judge_prompt(self):
        scripts = self.copy_skill("tastetest")
        self.assertTrue((scripts / "shoot.mjs").is_file())
        bin_dir = self.root.parent / "bin"
        bin_dir.mkdir()
        shutil.copy(REPO / "tests/fake_claude.py", bin_dir / "claude")
        log = self.root.parent / "events"
        (bin_dir / "python3").symlink_to(sys.executable)
        env = {"PATH": str(bin_dir), "FAKE_LOG": str(log)}
        self.write("demo/SKILL.md", "---\nname: demo\ndescription: test\n---\nGOOD\n")
        self.write("cases.json", json.dumps({"cases": [dict(id="one", prompt="write", output="out.md", facts=[])]}))
        for args in (("make", "--baseline", "--runs", "1", "--out", "plain"),
                     ("make", "--skill", "demo", "--runs", "1", "--out", "skill"),
                     ("judge", "plain", "skill", "--out", "verdicts.json")):
            run = self.run_script(scripts / "tastetest.py", *args, "--cases", "cases.json", env=env)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        prompt = (scripts.parent / "judge.md").read_text().strip()
        self.assertIn(prompt, json.loads(log.read_text().splitlines()[-1])["prompt"])
