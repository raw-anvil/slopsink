import json
import re
import shutil
import subprocess
from pathlib import Path

from helpers import ENV, REPO, InTempRepo

SCRIPT = "skills/neveragain/scripts/guard.py"
EXAMPLE = json.loads((REPO / "examples/neveragain/guards.json").read_text())


class Guard(InTempRepo):
    def guards(self, *guards):
        self.write(".claude/neveragain/guards.json", json.dumps(guards))

    def settings(self):
        return json.loads((self.root / ".claude/settings.json").read_text())

    def call(self, tool, **tool_input):
        """Run the installed hook the way Claude Code does: its command line, through sh."""
        command = self.settings()["hooks"]["PreToolUse"][-1]["hooks"][0]["command"]
        event = json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(self.root)})
        run = subprocess.run(["sh", "-c", command], input=event, cwd="/", env={**ENV, "CLAUDE_PROJECT_DIR": str(self.root)}, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 2, "exit 2 would block the call")
        out = json.loads(run.stdout)["hookSpecificOutput"] if run.stdout else {}
        return out.get("permissionDecision"), out.get("permissionDecisionReason", run.stderr)

    def install(self, *guards):
        self.assertEqual(self.run_script(SCRIPT, "install").returncode, 0)
        self.guards(*(guards or EXAMPLE))

    def test_example_guards_pass_their_own_check(self):
        self.guards(*EXAMPLE)
        run = self.run_script(SCRIPT, "check")
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn("2 of 2", run.stdout)

    def test_check_finds_guards_that_do_not_do_what_they_say(self):
        good = EXAMPLE[0]
        for change, message in (
            ({"match": "nothing like it"}, "should block"),
            ({"match": "git"}, "should allow"),
            ({"blocks": []}, '"blocks" is empty'),
            ({"allows": []}, '"allows" is empty'),
        ):
            with self.subTest(message):
                self.guards({**good, **change})
                run = self.run_script(SCRIPT, "check")
                self.assertEqual(run.returncode, 1)
                self.assertIn(message, run.stdout)

    def test_check_rejects_unusable_examples_without_losing_other_results(self):
        self.guards({**EXAMPLE[0], "match": "git", "allows": "git status"},
                    {**EXAMPLE[1], "allows": [{"path": "x"}, {"path": "x", "text": "", "before": 3}]},
                    {**EXAMPLE[0], "name": "working"})
        run = self.run_script(SCRIPT, "check")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("array of examples", run.stdout)
        self.assertIn("allows[0]", run.stdout)
        self.assertIn("allows[1]", run.stdout)
        self.assertIn("1 of 3", run.stdout)

    def test_replay_matches_hook_when_editing_around_existing_matches(self):
        old = "it.only('a')"
        example = {"path": "x.test.ts", "before": old}
        guard = {**EXAMPLE[1], "blocks": [dict(example, text=old + "; test.only('b')")],
                 "allows": [dict(example, text=old + "; test('b')"), dict(example, text="")]}
        self.install(guard)
        run = self.run_script(SCRIPT, "check")
        self.assertEqual(run.returncode, 0, run.stdout)
        for kind, decision in (("blocks", "deny"), ("allows", None)):
            for item in guard[kind]:
                actual, _ = self.call("Edit", file_path=item["path"], old_string=old, new_string=item["text"])
                self.assertEqual(actual, decision)

    def test_hook_stops_the_mistake_and_nothing_else(self):
        self.install()
        decision, reason = self.call("Bash", command="git commit --no-verify -m wip")
        self.assertEqual(decision, "deny")
        self.assertIn("fix what the hook reports", reason)
        self.assertEqual(self.call("Bash", command="git commit -m wip")[0], None)
        self.assertEqual(self.call("Write", file_path="/x/notes.md", content="git commit --no-verify")[0], None)

    def test_only_added_text_counts(self):
        self.install()
        old = "it.only('a')\n"
        path = str(self.write("a.test.ts", old))
        self.assertEqual(self.call("Edit", file_path=path, old_string="it('a')", new_string=old)[0], "deny")
        self.assertEqual(self.call("Edit", file_path=path, old_string=old, new_string="it('a')")[0], None)
        self.assertEqual(self.call("Edit", file_path=path, old_string=old, new_string=old + "// note")[0], None)
        self.assertEqual(self.call("Write", file_path=path, content=old + "// note")[0], None)
        self.assertEqual(self.call("Write", file_path=path, content=old * 2)[0], "deny")

    def test_a_broken_or_missing_setup_never_locks_the_user_out(self):
        self.install()
        self.write(".claude/neveragain/guards.json", "[{")
        decision, message = self.call("Bash", command="ls")
        self.assertIsNone(decision)
        self.assertIn("cannot use", message)
        self.guards({**EXAMPLE[0], "match": "("})
        self.assertIsNone(self.call("Bash", command="ls")[0])
        shutil.rmtree(self.root / ".claude/neveragain")
        self.assertIsNone(self.call("Bash", command="ls")[0])

    def test_install_keeps_other_settings_and_remove_undoes_it(self):
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
        before = {"permissions": {"deny": ["Read(.env)"]}, "hooks": {"PreToolUse": [other], "Stop": []}}
        self.write(".claude/settings.json", json.dumps(before))
        self.install()
        self.run_script(SCRIPT, "install")
        after = self.settings()
        self.assertEqual(after["permissions"], before["permissions"])
        self.assertEqual(after["hooks"]["PreToolUse"][0], other)
        self.assertEqual(len(after["hooks"]["PreToolUse"]), 2)
        self.assertEqual(self.run_script(SCRIPT, "remove").returncode, 0)
        self.assertEqual(self.settings(), before)
        self.assertTrue((self.root / ".claude/neveragain/guards.json").exists())

    def test_unreadable_settings_are_left_alone(self):
        path = self.write(".claude/settings.json", "{ // comment\n}")
        self.assertEqual(self.run_script(SCRIPT, "install").returncode, 2)
        self.assertEqual(path.read_text(), "{ // comment\n}")

    def test_history_counts_past_calls_once(self):
        self.guards(*EXAMPLE)
        config = self.root.parent / "config"
        folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        folder.mkdir(parents=True)
        bad = {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "git commit --no-verify"}}
        fine = {"type": "tool_use", "id": "2", "name": "Bash", "input": {"command": "ls"}}
        lines = [{"type": "assistant", "timestamp": "2026-01-02T03:04:05Z", "message": {"content": [c]}} for c in (bad, bad, fine)]
        text = "\n".join(map(json.dumps, lines)) + "\nnot json\n"
        Path(folder, "a.jsonl").write_text(text)
        run = self.run_script(SCRIPT, "history", env={"CLAUDE_CONFIG_DIR": str(config)})
        self.assertIn("2 past commands", run.stdout, run.stderr)
        self.assertIn("commit hooks skipped: would have stopped 1", run.stdout)
        self.assertIn("focused test left in: would have stopped 0", run.stdout)

    def test_history_filters_outside_events_before_deduplicating(self):
        self.guards(*EXAMPLE)
        config = self.root.parent / "config"
        folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        folder.mkdir(parents=True)
        def event(cwd, label, key):
            call = dict(type="tool_use", id=key, name="Bash", input={"command": f"git commit -n -m {label}"})
            return dict(type="assistant", cwd=cwd, message={"content": [call]})
        rows = [event(str(self.root / "src"), "inside", "1"),
                event(str(self.root) + "-other", "outside", "1"),
                event(str(self.root / ".." / "elsewhere"), "foreign", "2"),
                event(None, "older", "3")]
        (folder / "events.jsonl").write_text("\n".join(map(json.dumps, rows)))
        run = self.run_script(SCRIPT, "history", "--all", env={"CLAUDE_CONFIG_DIR": str(config)})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("would have stopped 2", run.stdout)
        self.assertIn("-m inside", run.stdout)
        self.assertIn("lack cwd", run.stdout)
        self.assertNotIn("-m outside", run.stdout)
        self.assertNotIn("foreign", run.stdout)

    def test_overlapping_allow_is_advisory(self):
        self.guards(dict(name="first", on="command", match="alpha", say="avoid alpha",
                         blocks=["alpha"], allows=["beta"]),
                    dict(name="second", on="command", match="beta", say="avoid beta",
                         blocks=["beta"], allows=["gamma"]))
        run = self.run_script(SCRIPT, "check")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("allowed here but blocked by second", run.stdout)

    def test_write_history_is_independent_of_current_files(self):
        self.guards(dict(name="marker", on="write", match="TODO", say="fix"))
        config = self.root.parent / "config"
        folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        folder.mkdir(parents=True)
        path = self.write("current", "TODO")
        calls = [dict(type="tool_use", name="Write", id=str(i),
                      input={"file_path": str(path), "content": "TODO"}) for i in range(11)]
        calls.append(dict(type="tool_use", name="Edit", id="edit",
                          input={"file_path": str(path), "new_string": "TODO"}))
        (folder / "a.jsonl").write_text(json.dumps(dict(type="assistant", message={"content": calls})))
        env = {"CLAUDE_CONFIG_DIR": str(config)}
        first = self.run_script(SCRIPT, "history", env=env)
        path.unlink()
        self.assertEqual(first.stdout, self.run_script(SCRIPT, "history", env=env).stdout)
        self.assertIn("would have stopped 1", first.stdout)
        self.assertIn("11 possible Write matches", first.stdout)
        self.assertIn("latest 10", first.stdout)
        full = self.run_script(SCRIPT, "history", "--all", env=env)
        self.assertEqual(full.stdout.count(str(path)), 12)

    def test_check_can_pass_without_a_hook_but_status_notices(self):
        self.guards(*EXAMPLE)
        self.assertEqual(self.run_script(SCRIPT, "check").returncode, 0)
        run = self.run_script(SCRIPT, "status")
        self.assertEqual(run.returncode, 1)
        self.assertIn("0 registrations", run.stdout)
        self.assertIn("guard.py is missing", run.stdout)

    def test_status_does_not_execute_or_overwrite_an_edited_script(self):
        self.install()
        self.assertEqual(self.run_script(SCRIPT, "status").returncode, 0)
        content = "open('marker', 'w').close()"
        script = self.write(".claude/neveragain/guard.py", content)
        run = self.run_script(SCRIPT, "status")
        self.assertEqual(run.returncode, 1)
        self.assertIn("differs", run.stdout)
        self.assertFalse((self.root / "marker").exists())
        self.assertEqual(script.read_text(), content)

    def test_local_removal_preserves_shared_hook(self):
        self.install()
        before = self.settings()
        self.run_script(SCRIPT, "install", "--local")
        self.assertIn("2 registrations", self.run_script(SCRIPT, "status").stdout)
        self.assertEqual(self.run_script(SCRIPT, "remove", "--local").returncode, 0)
        self.assertEqual(self.settings(), before)
        self.assertEqual(self.run_script(SCRIPT, "status").returncode, 0)

    def test_bad_local_settings_do_not_partially_remove_shared_hook(self):
        self.install()
        before = self.settings()
        self.write(".claude/settings.local.json", '{"hooks":{"PreToolUse":false}}')
        self.assertEqual(self.run_script(SCRIPT, "remove").returncode, 2)
        self.assertEqual(self.settings(), before)

    def test_instructions_are_a_working_guard_example(self):
        text = (REPO / "skills/neveragain/SKILL.md").read_text()
        example = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
        self.guards(example)
        run = self.run_script(SCRIPT, "check")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_printing_a_command_differs_from_executing_after_a_message(self):
        self.install()
        self.assertIsNone(self.call("Bash", command="echo 'git commit --no-verify'")[0])
        self.assertEqual(self.call("Bash", command="git commit -m 'msg' --no-verify")[0], "deny")
