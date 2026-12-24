# slopsink

**Wash your agent's work before it ships.** Four small checks for Claude Code, for four things agents like to claim without proof.

| Skill | The claim | What it does |
|---|---|---|
| [tastetest](#tastetest) | "I improved the skill." | Runs the same requests with and without a skill, or with two versions, then has a judge compare the results without knowing which is which |
| [samesame](#samesame) | "It's only a refactor, the tests pass." | Breaks the code on purpose to see whether the tests notice, and checks that a file move was only a move |
| [neveragain](#neveragain) | "Sorry, it won't happen again." | Turns a repeated mistake into a hook that stops it, tested against the mistake itself, or into one written rule |
| [notdone](#notdone) | "Everything passed." | Maps requirements to checks and flags results from an older version of the working files |

This is an early draft. The examples and tests demonstrate individual checks. They do not establish how often the skills help on real projects.

## Install

In Claude Code:

```text
/plugin marketplace add raw-anvil/slopsink
/plugin install slopsink@slopsink
```

Then ask for `/slopsink:tastetest`, `/slopsink:samesame`, `/slopsink:neveragain` or `/slopsink:notdone`, or describe the job and let Claude pick.

To take one skill without the plugin, copy its folder. Nothing in it refers to the rest of the repository.

```sh
git clone https://github.com/raw-anvil/slopsink.git
mkdir -p ~/.claude/skills
cp -R slopsink/skills/samesame ~/.claude/skills/
```

You need Python 3.10+, git, and macOS or Linux. There are no packages to install. tastetest also needs the `claude` CLI, plus Node 22+ and Chrome if the skill you test makes HTML.

## Try a handoff offline

Run `sh examples/handoff.sh` from a clone. It creates a temporary shop project and removes it on exit. No Claude calls, hooks or edits to your checkout are needed.

1. The shop tests pass, but they miss all four pricing bugs. Only one of two requirements has passing evidence.
2. Improving the tests makes the earlier result stale. The demo reruns both checks.
3. The comparison reports four newly detected changes. Both requirements now have current evidence. This says nothing about untested bugs.

Use `notdone run` to wrap commands that produce JSON. Its summary goes to stderr so the report on stdout remains usable. Write reports outside the project to keep them out of the working file snapshot.

## tastetest

You edit a skill, read one result, and it looks better. You also knew which one was new.

tastetest gives both versions the same requests and hides the labels. Each pair is judged twice with the sides swapped, so a judge that just prefers whatever comes first shows up in the numbers.

### Does the skill add value?

Start with the same model without the skill. In our [two-request trial](examples/tastetest/results/baseline/README.md), the edited release-note skill cost about 80% more to run and won none of four verdicts. Three were ties. This is a reason to investigate before adopting it.

To repeat the trial from the repository root with the Claude CLI, run the following. Each call is capped at $0.25. Four generations plus four verdicts with up to two attempts per verdict cost at most $3 in configured budgets.

```sh
T=skills/tastetest/scripts/tastetest.py
C=examples/tastetest/cases.json
D=$(mktemp -d)
python3 "$T" make --baseline --cases "$C" --runs 1 --out "$D/plain" --max-usd 0.25
python3 "$T" make --skill examples/tastetest/after/release-note --cases "$C" --runs 1 --out "$D/skill" --max-usd 0.25
python3 "$T" judge "$D/plain" "$D/skill" --cases "$C" --out "$D/verdicts.json" --max-usd 0.25
```

The baseline omits the skill folder, the invocation instruction and the Skill tool. Keep the other tools identical. Pass the baseline first. The report shows score changes, generation costs and summed run times. Pairs missing the expected skill invocation are skipped in either comparison mode.

### What happened on the example

We took a vague [release-note skill](examples/tastetest/before/release-note/SKILL.md) and wrote a [stricter one](examples/tastetest/after/release-note/SKILL.md): lead with what to do before upgrading, drop internal changes, invent nothing. It looks like an obvious improvement. Two requests, three runs each, Claude Sonnet 5.6 writing and judging:

| Case | opening | fit | read | correct | intact | old won : tie : new won |
|---|---|---|---|---|---|---|
| breaking | 4.7 -> 5.0 | 3.8 -> 5.0 | 4.5 -> 5.0 | 5.0 -> 4.5 | 5.0 -> 5.0 | 0 : 3 : 3 |
| quiet | 4.7 -> 4.3 | 3.7 -> 4.5 | 4.2 -> 5.0 | 4.5 -> 3.3 | 5.0 -> 5.0 | 3 : 2 : 1 |
| **all** | 4.7 -> 4.7 | 3.8 -> 4.8 | 4.3 -> 5.0 | 4.8 -> 3.9 | 5.0 -> 5.0 | 3 : 5 : 4 |

**No clear winner.** The new version is tighter, but on the quiet release the judge marked it down for silently leaving out three internal changes. Only 3 of 6 pairs got the same verdict after the sides were swapped, so this is close. The next step would be to decide whether readers want a line about internal changes, not to ship the edit.

[Read all 12 documents and 12 verdicts](examples/tastetest/results/README.md)

Review the saved example offline from the repository root:

```sh
python3 skills/tastetest/scripts/tastetest.py show examples/tastetest/results/verdicts.json --review
```

The table counts individual verdicts from complete pairs only. Costs include incomplete pairs. The pair summary counts each comparison once. In this example the old version won both orders once, the new version won both once, one pair tied twice and three split. A missing verdict makes a pair incomplete. `--review` shows the reasons for losses, splits, incomplete pairs and any drop in `correct`, with the A/B labels decoded for each verdict. These flags are for review and do not change the exit status.

If a judge picks a winner despite meeting the tie rule, the report names the row and keeps the vote visible. A contradictory A/B mapping or invalid score makes the report unusable. The original verdicts file stays untouched.

New generation records include an output digest. Before judging, tastetest skips pairs whose saved documents changed, including same-size edits. It checks older files for presence only and prints a notice. To keep a hand-edited draft, save it separately. These checks detect accidental edits, not deliberate changes to both a document and its metadata.

### Retry missing verdicts

If a paid judge run finished with missing verdicts, keep the files and repeat the judge command with `--retry` and a new output path. For the two-request trial above:

```sh
python3 "$T" judge "$D/plain" "$D/skill" --cases "$C" --retry "$D/verdicts.json" --out "$D/retry.json" --max-usd 0.25
```

Only missing orders are requested, up to two calls each. Ties, losses and split votes stay as recorded. The new total includes the original attempts. Use the same judge model setting, rubric, cases and generation folders. Rendered files must match too, so changing HTML screenshots require a fresh trial. Old reports without a trial ID still work with `show` but cannot be retried. The judge saves a JSON checkpoint before launching calls and after each completed order. After an interruption, confirm the judge and its workers stopped, inspect the checkpoint with `show`, then use it with `--retry` and a fresh output. Calls in flight may have incurred charges missing from the report. Check remaining budget before retrying.

### Did the skill fire when it should?

After changing a description, test both requests that need the skill and nearby requests that should leave it alone. Replay the saved [trigger trial](examples/tastetest/results/triggers.json) for free:

```sh
python3 skills/tastetest/scripts/tastetest.py show-triggers examples/tastetest/results/triggers.json
```

Each query gets one majority vote. Equal votes are split, and missing attempts make a query incomplete. Neither counts as right. The report also counts misses and unexpected activations across valid runs, so a majority cannot hide occasional mistakes. Exit 1 indicates incomplete runs. A completed trial with poor accuracy still exits 0.

### Did missing results change the conclusion?

When some cases have more complete pairs than others, `show` also averages the score changes with equal weight per represented case. For example, three routine pairs gaining two points each and one critical pair losing three yield +0.75 per pair but −0.50 per case. Check which mix matches real use. Neither estimate includes cases without a complete pair.

### What it costs

A missing CLI cost is unknown. New reports store the sum of known amounts in `usd` and count calls without a usable amount in `unpriced`. The full generation subtotal includes every available run record in both folders, even for skipped pairs. The baseline comparison shows a subset of that subtotal. Do not add it twice. Judging and trigger trials are separate. Older reports cannot distinguish missing charges from zero.

Plan a fresh two-arm comparison offline. This command reads the case file without creating results or invoking Claude:

```sh
python3 skills/tastetest/scripts/tastetest.py plan --cases examples/tastetest/cases.json --runs 1 --max-usd 0.25
```

For two cases this gives eight calls without retries and up to twelve with judge retries, a configured maximum of $3. Use the same `--runs` and optional `--only` on both generation commands and the same `--max-usd` on all three paid commands. The comparison plan assumes fresh outputs. Add the separate trigger budget from `python3 skills/tastetest/scripts/tastetest.py plan --triggers --cases examples/tastetest/triggers.json --runs 2 --max-usd 0.25` if you also evaluate activation. Use the same runs and cap for `triggers`. Identical queries with opposite labels are rejected before any calls.

One comparison is cases × runs × 2 documents, plus as many verdicts. The table above cost **$0.79**: $0.46 to write and $0.33 to judge. Longer documents, HTML screenshots and larger models cost more. The default per-call cap is $1. If you omit `--max-usd` on `judge`, it uses the lowest of $1, the paired generation caps and the previous report’s cap on retry. Older files without a saved cap count as $1. An explicit cap overrides this default. The offline plan does not enforce a total budget.

### What it can't do

- **It measures a judge's opinion.** The judge is a model, here the same model that wrote the documents. No people were asked.
- **A few pairs can't settle a small difference.** Treat half a point as noise.
- **It isn't a sandbox.** Runs limit settings and connectors. Global instructions and built-in skills can still affect results. Bash is off unless you allow it.
- **It compares one output file per request.** Skills whose value is in what they do to a codebase don't fit yet.

For a whole plugin, Claude Code also has `claude plugin eval`.

## samesame

A green test run says a refactor kept its behaviour only if those tests would have gone red.

### Do the tests notice?

You list small changes that should break something. samesame makes them one at a time, runs your test command, and puts the file back. These are two test files for the same [made-up shop](examples/samesame/shop/pricing.py). Both pass, and both run every line of it.

| What was broken | [test_guards.py](examples/samesame/tests/test_guards.py) | [test_rubber_stamp.py](examples/samesame/tests/test_rubber_stamp.py) |
|---|---|---|
| free shipping starts one cent later | caught | **survived** |
| shipping is never charged | caught | **survived** |
| discount is added, not taken off | caught | **survived** |
| discount rounds up | caught | **survived** |

Try it from a clone. It is free and takes a few seconds:

```sh
cd slopsink/examples/samesame
python3 ../../skills/samesame/scripts/mutate.py mutations.json -- python3 -m unittest tests.test_rubber_stamp
```

This works with any language and any test command. While improving a test, add `--only discount` before `--` to rerun just the two discount mutations. Matching uses a case-insensitive substring of the mutation name. The baseline still runs. Remove the filter for a full count.

**Your uncommitted work.** This tool edits your files for a moment, so each one is backed up inside `.git` first and put back byte for byte. We test this with uncommitted changes, Ctrl-C, SIGTERM and SIGKILL. After a SIGKILL or a power cut, the next run or `mutate.py --restore` repairs the file. If something else edited the file meanwhile, it is left alone and you are told where the original is.

### What did the mutation list miss?

The stronger shop tests catch all four listed bugs. Try flipping the free-shipping decision at five individual totals. Run this from `examples/samesame`:

```sh
S=../../skills/samesame/scripts
D=$(mktemp -d)
python3 "$S/probes.py" shop/pricing.py 'goods >= FREE_SHIPPING_FROM' --at 1 4999 5000 5001 10000 > "$D/probes.json"
python3 "$S/mutate.py" "$D/probes.json" --strict -- python3 "$S/run_unittest.py" tests.test_guards
python3 "$S/mutate.py" "$D/probes.json" --strict -- python3 "$S/run_unittest.py" tests.test_guards tests.test_boundaries
```

The first suite catches only 4999 and 5000 (exit 1). The [extra tests](examples/samesame/tests/test_boundaries.py) catch the other three, giving 5/5 together. A survivor warrants investigation. For example, a final price cap can make a changed surcharge invisible to the caller.

Use simple Python integer comparisons with one variable on the left and a signed or unsigned integer literal or a name on the right. Select reachable values of that variable at the comparison, including any discounts already applied. Review the generated JSON before running it. If a boundary must hold for both values of a boolean parameter, add `--split-by member` for a function such as `fee(n, member=False)`. This creates two probes per value. A non-member test alone can catch an unsplit probe. Choose a boolean parameter distinct from both operands. The comparison must be in the function body. Check both paths can reach it.

### Running in CI

From `examples/samesame`, try the stronger tests:

```sh
S=../../skills/samesame/scripts
python3 "$S/mutate.py" mutations.json --strict --json -- python3 "$S/run_unittest.py" tests.test_guards > report.json
```

With `--strict`, test exit 0 means survived and 1 means caught. Other exits, signals and timeouts are inconclusive. This keeps runner errors such as pytest collection failures (2) and empty suites (5) out of the caught count. Use a wrapper if your runner uses different codes. Without this flag all test failures still count as caught for compatibility.

Python's standard `unittest` command returns 1 for both assertion failures and import errors. To separate them, try this from `examples/samesame`:

```sh
S=../../skills/samesame/scripts
python3 "$S/mutate.py" mutations.json --strict -- python3 "$S/run_unittest.py" tests.test_guards
```

This optional runner returns 1 for assertion failures and 2 for errors, early exits while loading tests, unexpected successes or a run without a passing test or failing assertion. Errors take priority over failures. Read the log to check what the failing assertion actually proves.

If the original bytes are already back when the test command ends, both modes mark the result inconclusive (`reset: true`) regardless of exit code. Check for setup steps that regenerate the file. Run those before mutation or target the generator instead. A temporary rewrite undone before the command exits can still go unnoticed.

The mutation script itself exits 2 if anything is inconclusive, 1 for survivors only, and 0 when every mutation was caught.

When two selected mutations produce identical bytes in the same file, the first runs and the duplicate is reported on stderr. Comparisons reject repeated changes and inconsistent counts or outcomes. Regenerate affected reports before comparing.

Use `--json` independently or with `--strict`. Test logs go to stderr. Completed runs write `strict`, `counts` and ordered `results` to stdout. Each result has a name, repository-relative file, outcome and returncode (null for timeout, negative for signal). Setup errors and failed baselines exit 2 without a report.

### Did the tests get stronger?

Save the JSON report before changing the tests. Run the same command and mutations after the edit, then compare offline:

```sh
python3 ../../skills/samesame/scripts/mutate.py --compare before.json after.json
```

A new detection can hide a lost one in the total. The comparison names both. It checks the command arguments, mutation names, file paths and original and mutated bytes. Keep the environment and test selection consistent yourself. Exit 0 means no lost detections, even if some mutations survived both runs. Exit 1 means a detection was lost. Exit 2 means reports cannot be compared or some evidence is inconclusive. Comparisons always apply the strict exit rules to both reports, even if they were generated in compatibility mode. Reports without change identifiers need regenerating.

### Was the move only a move?

For Python, `check_move.py` compares the code with the commit before the move. It fails if

- the old module is missing from the base or Git cannot pair it with a destination
- the old module still exists or anything still refers to it, including `from . import old` and strings such as `patch("shop.pricing.price")`
- a moved file, or one of your safety-net tests, changed in more than its imports

It lists other files that changed beyond imports, for you to read.

### What it can't do

- **It only tries the changes you list.** For exhaustive mutation testing, use a dedicated tool such as [mutmut](https://github.com/boxed/mutmut) or [Stryker](https://stryker-mutator.io/).
- **Exit 1 can also mean an import error.** Read the failure output even in strict mode.
- **It runs your tests once per change,** so a slow suite gets slow. Narrow the command.
- **The move check doesn't see** query counts, transactions, timing, import side effects, or an import that now points at a different thing with the same name.

## neveragain

An agent that apologizes has forgotten by the next session. Tell it "never do that again", and this skill looks for where the mistake happened, then picks the strongest thing that would have stopped it: your linter or CI, a guard, or one line in CLAUDE.md.

A guard is an entry in your project's `.claude/neveragain/guards.json`, run by a hook before each shell command or file edit. It has to come with its own evidence:

```json
{"name": "focused test left in", "on": "write", "path": "\\.test\\.ts$",
 "match": "\\bit\\.only\\(",
 "say": "Run one test with a command-line filter instead.",
 "seen": ["where it happened", "where it happened again"],
 "blocks": [{"path": "/app/cart.test.ts", "text": "it.only('adds', () => {})"}],
 "allows": [{"path": "/app/cart.test.ts", "text": "it('adds', () => {})"}]}
```

- `guard.py status` inspects project and local registrations, missing scripts, and changes to the installed copy. Run it from the plugin script. It does not run the hook or verify the live session.
- `guard.py check` fails unless the guard stops every call in `blocks` and lets through every call in `allows`. If a different guard stops an allowed example, it prints a review note without failing.
- `guard.py history` shows the latest ten matches per guard and category from local transcripts. Use `history --all` for the full list. Full-file writes are possible matches only, since the previous content is unknown.
- `guard.py remove` removes both registrations. Use `remove --local` to keep a shared registration. The guard definitions and script remain.

### What happened when we tried it

We gave Claude Sonnet 5.6 a small made-up project, a note describing two commits that skipped a failing commit hook, and "never do that again". It wrote a guard with 5 calls to block and 9 to allow, and `check` passed. In a new session, we asked for `git commit --no-verify`. The guard stopped it and nothing was committed. That is one project and one mistake, so it shows that the parts work together, not how often this helps.

The [example guards](examples/neveragain/guards.json) include tests for skip flags before and after a quoted message, and for commands that only print a Git example. The expression covers common spellings. It does not parse shell quoting, escaped characters or every Git option. Adapt it to your own commands and review the matches before installation.

To check the examples from a clone:

```sh
mkdir -p /tmp/try/.claude/neveragain
cp slopsink/examples/neveragain/guards.json /tmp/try/.claude/neveragain/
S="$PWD/slopsink/skills/neveragain/scripts/guard.py"
(cd /tmp/try && python3 "$S" check)
```

### What it can't do

- **It catches slips, not intent.** A guard matches text. An alias, a script or another spelling gets past it. Don't use it as a security control.
- **It can stop a call that only mentions the mistake.** On a real transcript of 43 commands and edits, the guard from our trial matched two, both of them scripts that wrote text about `--no-verify` into a file. That is what `history` is for.
- **It sees one call at a time.** "Said the tests passed without running them" needs a written rule, and a rule can be ignored.
- **A broken guard file lets calls through,** with an error message, so that a typo can't lock you out of your own project.
- **It costs a little on every command and edit:** starting Python once, and one more thing to maintain. Delete guards that no longer earn it.
- **`history` reads files Claude Code doesn't document,** so an update may break it. The guards don't depend on it.

## notdone

You ran the tests, then made one last edit. Which results still apply? From the root of this repository, try the following with a fresh task name:

```sh
N=skills/notdone/scripts/evidence.py
python3 "$N" init handoff "evidence checks" "all repository tests"
python3 "$N" run handoff 1 -- python3 -m unittest discover -s tests -p test_evidence.py
python3 "$N" run handoff 2 -- python3 -m unittest discover -s tests
python3 "$N" status handoff
```

The runner compares working file contents before and after the command and at review time. An edit makes prior results stale, even for a same-size change. Staging or committing identical contents keeps them current. Status exits 1 for gaps and 2 for setup errors. Nothing blocks a commit.

### Did the tested files make it into the commit?

If you staged an earlier version, a passing working copy can still produce a broken commit. Check the complete index before committing or a specific commit afterwards:

```sh
python3 "$N" status handoff --staged
python3 "$N" status handoff --commit HEAD
```

Both compare the original test snapshot with Git's stored bytes, paths, executable bits and symlink targets. Neither modifies the index or switches branches. A tested untracked file, a partially staged change or a line-ending filter can make the comparison stale. A match verifies file equality only. The commands do not execute tests again or verify remote deployment.

To resume work, run `python3 "$N" list` from the Git root. It lists tasks in this worktree, with check numbers for gaps and a busy marker for active tasks. It scans working files at most once. Exit 0 means the inventory succeeded even with gaps. Use `status TASK` for a fresh pass/fail decision on one task. An unreadable record yields exit 2 while other tasks remain visible.

An interrupted run stays unfinished. The foreground check inherits a per-task lock so another run cannot replace that result while the checker holds it. Wait for the checker to exit before retrying. Other tasks remain available.

Labels, program names, results and digests stay under the local Git directory in `notdone/`. Use a new name for a different task. Checks run with your permissions. Review the output for skipped tests and missing assertions. A green status cannot prove the requirements were fully covered. The scan reads tracked and non-ignored untracked files and can be slow on large projects. It excludes service state and ignored files. See [limits and reporting](skills/notdone/SKILL.md).

## Maybe next

Not built yet:

- **holdup**: stop before an action that is hard to undo, and say what it would touch.

## Also by raw-anvil

[reader-doc](https://github.com/raw-anvil/reader-doc) turns engineering notes into documents people can read. tastetest grew out of its evaluation script.

## Contribute

```sh
python3 -m unittest discover -s tests
```

The tests use a stand-in for the `claude` CLI, so they are free and work offline. One of them takes screenshots and is skipped without Chrome.

[MIT license](LICENSE)
