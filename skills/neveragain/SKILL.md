---
name: neveragain
description: Turn a repeated agent mistake into something that prevents it - a hook that stops the exact call, or one line in CLAUDE.md. Tests the hook against the past mistake and against legitimate calls. Use when the user says "never do that again", "you keep doing this", "make this a rule", or when the same correction comes up a second time.
---

# neveragain

An apology does not carry over to the next session. A check does, and a written rule might. Pick the strongest one that fits, and show that it would have caught the mistake.

## 1. Pin down the mistake

Write two lines: what was done, and what made it seem right at the time. "Was careless" is not a cause. "The commit hook failed on code I had not touched, so I skipped it" is.

Find where it happened: this conversation, git history, review comments. Real commands and real text, not a paraphrase. **If you can find it only once, say so and ask before adding anything.** One slip rarely justifies a permanent rule, unless it was costly.

Look for an existing rule or check on the same subject. Fix that one instead of adding a second.

## 2. Pick where it goes

| The mistake | Goes in |
|---|---|
| A linter, type checker, test or CI job can see it | That tool. It covers people too |
| Visible in one shell command, or in text being written to a file | A guard (step 3) |
| Needs judgement or context | One line in CLAUDE.md, or in `.claude/rules/` with `paths` if it concerns some files only |
| A skill's own instructions led to it | That skill |

A rule is one line: "When X, do Y", specific enough to tell whether it was followed. It is a request, and may be ignored. If a rule for this already exists and was ignored, a guard is the next step, not louder wording.

Show the user the exact change and where it goes. Wait for a yes before editing CLAUDE.md, settings or guards.

## 3. Add a guard

Run from the project folder. `install` copies one script into `.claude/neveragain/` and adds a `PreToolUse` hook to `.claude/settings.json`, which teammates get too. Use `install --local` for local registration. The script and guards file are shared paths in either mode. Check what Git will include before committing. Review an existing installed script before reinstalling because install refreshes that copy.

```sh
G="${CLAUDE_SKILL_DIR}/scripts/guard.py"
python3 "$G" install
```

Add an entry to `.claude/neveragain/guards.json`. This small example covers a flag immediately after `git commit`. Include the actual argument orders you have observed in your project.

```json
{"name": "commit hooks skipped", "on": "command",
 "match": "(?:^|[;&|\\n])[ \\t]*git[ \\t]+commit[ \\t]+--no-verify(?=$|[\\s;&|])",
 "say": "Commit without --no-verify and fix what the hook reports.",
 "seen": ["2026-03-02 skipped a failing linter", "2026-03-09 again, CI failed"],
 "blocks": ["git commit --no-verify -m wip"],
 "allows": ["git commit -m 'explain why --no-verify is banned'", "echo 'git commit --no-verify'"]}
```

- `on`: `command` for shell commands, `write` for text added by Edit or Write. `path` narrows `write` to some files.
- `match` and `path` are Python regular expressions, searched anywhere. In JSON, write a backslash twice.
- `say`: what to do instead. The agent reads this when it is stopped.
- `blocks`: the real calls from step 1. `allows`: the closest legitimate calls you can think of, including ones that only mention the pattern.

Both example lists must be JSON arrays. For a write guard, use `{"path":"cart.test.ts","before":"it.only('a')","text":"it.only('a'); it('b')"}` in `allows` to verify an edit beside an existing match. Omit `before` for an insertion. Guards compare match counts, so replacing one match with another can go unnoticed.

Then test it, both ways:

```sh
python3 "$G" status
python3 "$G" check
python3 "$G" history
```

Run `status` from the plugin copy. It inspects registrations and script drift without executing the installed copy. It cannot prove a live session loaded the hook. A passing `check` only validates the examples, even if the hook is absent. `check` must pass. `history` reads this project's local transcripts and shows the latest ten matches per guard and category. Use `history --all` when truncated. History skips events whose recorded working directory is outside this project or invalid. Directory names can map to the same transcript folder. When cwd is missing, confirm the calls belong to this project before treating them as repeated mistakes. Review examples allowed by one guard but stopped by another. Full-file Write matches are uncertain because the previous content is unknown. Report them separately. If it holds calls that were fine, narrow the pattern and add them to `allows`. If the original mistake is missing, find out why.

The hook starts working in a new session.

## 4. Report

Say what was added and where, the `check` result, how many past calls it would have stopped and how many of those were fine, and how to undo it: delete the entry, `guard.py remove --local` for the local registration, or `guard.py remove` for both registrations.

## Limits

A guard matches text. A different spelling, a script or an alias gets past it, so it catches slips and not intent. If `guards.json` is broken, the hook reports an error and lets calls through.

Every rule and guard costs attention later. When adding one, look for one that no longer earns its place and suggest removing it.
