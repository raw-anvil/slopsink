import subprocess
import sys
import time

from helpers import ENV, REPO, InTempRepo

SCRIPT = "skills/notdone/scripts/evidence.py"


class Evidence(InTempRepo):
    def setUp(self):
        super().setUp()
        self.source = self.write("price.py", "price = 5\n")
        self.write(".gitignore", "cache/\n")
        self.commit()
        self.assertEqual(self.check("init", "price", "total").returncode, 0)

    def check(self, *args):
        return self.run_script(SCRIPT, *args)

    def run_check(self, *command):
        return self.check("run", "price", "1", "--", *command)

    def status(self):
        return self.check("status", "price")

    def test_pass_goes_stale_and_reverts_with_content(self):
        self.assertIn("not run", self.status().stdout)
        self.assertEqual(self.run_check("true").returncode, 0)
        self.source.write_text("price = 6\n")
        self.assertIn("stale", self.status().stdout)
        self.source.write_text("price = 5\n")
        self.assertEqual(self.status().returncode, 0)
        self.source.unlink()
        self.assertEqual(self.status().returncode, 1)

    def test_untracked_changes_count_but_ignored_outputs_do_not(self):
        self.run_check("true")
        self.write("cache/out", "ignored")
        self.assertEqual(self.status().returncode, 0)
        self.write("new.py", "new")
        self.assertIn("stale", self.status().stdout)
        self.run_check("true")
        self.commit()
        self.assertEqual(self.status().returncode, 0)

    def test_a_failed_or_missing_command_replaces_the_last_pass(self):
        self.run_check("true")
        self.assertEqual(self.run_check("false").returncode, 1)
        self.assertIn("failed (exit 1)", self.status().stdout)
        self.run_check("true")
        self.assertEqual(self.run_check("./nonexistent").returncode, 2)
        self.assertIn("unfinished", self.status().stdout)

    def test_edits_during_a_check_never_count_as_passing(self):
        run = self.run_check(sys.executable, "-c", "open('price.py','w').close()")
        self.assertEqual(run.returncode, 1)
        self.assertIn("changed during check", self.status().stdout)

    def test_reports_gaps_without_storing_command_arguments(self):
        self.check("init", "release", "unit", "integration")
        self.check("run", "release", "1", "--", "true", "private-arg")
        result = self.check("status", "release")
        self.assertEqual(result.returncode, 1)
        self.assertIn("1/2", result.stdout)
        self.assertNotIn("private-arg", (self.root / ".git/notdone/release.json").read_text())
        self.assertEqual(self.check("init", "release", "overwrite").returncode, 2)

    def test_check_output_is_still_machine_readable(self):
        result = self.run_check(sys.executable, "-c", "print('[1,2]')")
        self.assertEqual(result.stdout, "[1,2]\n")
        self.assertIn("total — passed", result.stderr)

    def test_invalid_task_or_index_never_runs_command(self):
        self.assertEqual(self.check("init", "../other", "bad").returncode, 2)
        self.assertEqual(self.check("run", "price", "0", "--", "touch", "marker").returncode, 2)
        self.assertFalse((self.root / "marker").exists())

    def test_interrupted_wrapper_does_not_unlock_a_live_check(self):
        self.check("init", "other", "independent")
        child = """from pathlib import Path
import time
Path('.git/ready').touch()
for _ in range(500):
    if Path('.git/release').exists():
        break
    time.sleep(.02)
"""
        wrapper = subprocess.Popen([sys.executable, REPO / SCRIPT, "run", "price", "1",
                                    "--", sys.executable, "-c", child], cwd=self.root, env=ENV,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(250):
                if (self.root / ".git/ready").exists():
                    break
                time.sleep(.02)
            self.assertTrue((self.root / ".git/ready").exists())
            wrapper.kill()
            wrapper.wait(timeout=5)
            listing = self.check("list")
            self.assertIn("price — busy", listing.stdout)
            self.assertIn("other — 0/1", listing.stdout)
            retry = self.run_check("true")
            self.assertEqual(retry.returncode, 2, retry.stderr)
            self.assertIn("still running", retry.stderr)
            self.assertEqual(self.check("run", "other", "1", "--", "true").returncode, 0)
        finally:
            (self.root / ".git/release").touch()
            wrapper.wait(timeout=5)
        for _ in range(50):
            status = self.status()
            if status.returncode != 2:
                break
            time.sleep(.02)
        self.assertIn("unfinished", status.stdout)
        self.assertEqual(self.run_check("true").returncode, 0)

    def test_partial_staging_and_committed_content_are_independent(self):
        self.source.write_text("price = 9\n")
        self.git("add", "price.py")
        self.source.write_text("price = 5\n")
        self.assertEqual(self.run_check(sys.executable, "-B", "-c", "import price; assert price.price == 5").returncode, 0)
        self.assertEqual(self.status().returncode, 0)
        before = self.git("status", "--porcelain")
        self.assertEqual(self.check("status", "price", "--staged").returncode, 1)
        self.assertEqual(self.check("status", "price", "--commit", "HEAD").returncode, 0)
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("show", ":price.py"), "price = 9\n")
        self.git("add", "price.py")
        self.source.write_text("price = 7\n")
        self.assertEqual(self.status().returncode, 1)
        self.assertEqual(self.check("status", "price", "--staged").returncode, 0)
        self.commit()
        self.assertEqual(self.check("status", "price", "--commit", "HEAD").returncode, 1)
        self.assertEqual(self.check("status", "price", "--commit", "HEAD~1").returncode, 0)

    def test_git_snapshot_includes_modes_links_and_unusual_paths(self):
        target = self.write("sub dir/a\tb\n.txt", "")
        target.write_bytes(b"\x00\xff" * 600000)
        target.chmod(0o755)
        (self.root / "link").symlink_to("missing")
        self.write("empty", "")
        self.run_check("true")
        self.assertEqual(self.check("status", "price", "--staged").returncode, 1)
        self.commit()
        for args in (("--staged",), ("--commit", "HEAD")):
            result = self.check("status", "price", *args)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.git("update-index", "--chmod=-x", "sub dir/a\tb\n.txt")
        self.assertEqual(self.check("status", "price", "--staged").returncode, 1)

    def test_intent_to_add_is_not_a_staged_file(self):
        self.run_check("true")
        future = self.write("future", "")
        self.git("add", "-N", "future")
        self.assertEqual(self.status().returncode, 1)
        self.assertEqual(self.check("status", "price", "--staged").returncode, 0)
        future.unlink()
        self.assertEqual(self.check("status", "price", "--staged").returncode, 0)
        self.assertEqual(self.check("status", "price", "--commit", "no-such-ref").returncode, 2)

    def test_resume_multiple_tasks_after_edits(self):
        self.run_check("true")
        self.check("init", "api", "contract", "integration")
        self.check("run", "api", "1", "--", "false")
        listing = self.check("list")
        self.assertEqual(listing.returncode, 0)
        self.assertEqual(listing.stdout.splitlines(), [
            "api — 0/2 passed · 1 failed (exit 1), 2 not run",
            "price — 1/1 passed",
        ])
        self.source.write_text("price = 7")
        self.assertIn("price — 0/1 passed · 1 stale", self.check("list").stdout)

    def test_empty_or_invalid_task_does_not_pass_or_hide_other_tasks(self):
        self.check("init", "other", "still visible")
        for record in ("[]", "{}", "[null]", "[", '[{"label":" "}]'):
            (self.root / ".git/notdone/price.json").write_text(record)
            self.assertEqual(self.status().returncode, 2)
            listing = self.check("list")
            self.assertEqual(listing.returncode, 2)
            self.assertIn("price", listing.stderr)
            self.assertIn("other — 0/1", listing.stdout)

    def test_file_to_directory_refactor_is_stable_across_staging(self):
        self.source.unlink()
        nested = self.write("price.py/current", "price = 5")
        run = self.run_check("grep", "5", "price.py/current")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.check("status", "price", "--staged").returncode, 1)
        self.git("add", "-A")
        self.assertEqual(self.status().returncode, 0)
        self.assertEqual(self.check("status", "price", "--staged").returncode, 0)
        nested.write_text("price = 6")
        self.assertEqual(self.status().returncode, 1)

    def test_old_index_paths_do_not_follow_a_replacement_symlink(self):
        self.write("config/current", "v1")
        self.commit()
        folder = self.root / "config"
        folder.rename(self.root / "cache")
        folder.symlink_to("cache")
        self.assertEqual(self.run_check("test", "-L", "config").returncode, 0)
        self.git("add", "-A")
        self.assertEqual(self.status().returncode, 0)
        self.assertEqual(self.check("status", "price", "--staged").returncode, 0)
        folder.unlink()
        folder.symlink_to("other")
        self.assertEqual(self.status().returncode, 1)
