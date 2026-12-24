---
name: samesame
description: Check that a refactor kept its behaviour. Breaks the code on purpose to see whether the tests notice, and checks that a Python file move changed nothing but imports. Use when moving, renaming or splitting code that should behave the same afterwards, or when asked whether tests would really catch a mistake.
---

# samesame

Passing tests only help a refactor if they would fail when the behaviour changes. Find that out first, then move the code.

The scripts need Python 3.10+, git, and macOS or Linux. Run them from the project.

## 1. Before the refactor: do the tests notice?

1. Find the tests that cover the code about to move. If there are none, write some through a public entry point that will survive the move. Work out expected values by hand from the rules. Do not paste in what the code returns today.
   When improving an existing suite, measure it before editing it. Keep a copy of the initial tests outside the project if a replay is requested. Use the same mutation list and command before and after.

2. Write a mutation list. Take one entry for each branch, boundary, operator and constant that matters:

   ```json
   [{"name": "free shipping starts one cent later", "file": "shop/pricing.py",
     "find": "goods >= FREE_FROM", "replace": "goods > FREE_FROM"}]
   ```

   Include interactions between rules. Check zero, both sides of each threshold and a value well beyond it when valid. Try switching a flag at a boundary, reordering adjustments, or applying a limit too early. Reserve a few independent plausible bugs to check after editing the tests. Record any survivors separately, even if the initial list is all green.

   For simple Python integer thresholds, generate independent probes without executing the source. For example, `python3 "${CLAUDE_SKILL_DIR}/scripts/probes.py" billing.py 'n >= 40' --at 0 39 40 41 100` prints a second mutation list. Each entry reverses the comparison at just one selected value. Use valid values at the comparison, after any transformations. Save the list outside the project, review it and run it separately with the same test command. Check whether later rules like caps hide the effect before diagnosing a survivor. If a boundary must hold for both values of a boolean parameter, add `--split-by member` for a function such as `fee(n, member=False)`. This creates two probes per value. A non-member test alone can catch an unsplit probe. Use actual booleans and check both paths can reach the comparison.

   `find` must occur exactly once in the file. Keep the list outside the commit unless the user wants it.
3. Run it with the project's own test command, narrowed to those tests:

   ```sh
   python3 "${CLAUDE_SKILL_DIR}/scripts/mutate.py" mutations.json -- pytest -q tests/test_pricing.py
   ```

   For runners that return 1 on test failure, use `--strict` before `--`. Only 1 counts as caught. Other nonzero codes, signals and timeouts are inconclusive. Retry those cases before claiming coverage. For CI add `--json` to get counts and individual outcomes on stdout with test logs on stderr. Exit 2 means inconclusive or unusable, 1 means survivors, 0 means all caught.

   When two selected mutations produce identical bytes in the same file, the first runs and the duplicate is reported on stderr. Comparisons reject repeated changes and inconsistent counts or outcomes. Regenerate affected reports before comparing.

   For a before/after comparison, run with `--strict --json` and redirect stdout to separate reports outside the project. Exit 1 from the initial run means some changes survived. Continue with the test improvements. Comparisons always apply the strict exit rules. Compare the two full runs with `python3 "${CLAUDE_SKILL_DIR}/scripts/mutate.py" --compare before.json after.json`. Check lost detections even when the total improves. Exit 0 here means no losses, even if both reports contain survivors.

   Run it in the foreground. While it runs, source files are briefly wrong, so do not edit, commit or run other tests in the same checkout.
4. For every line that says **survived**, strengthen the tests and run again. For a quick iteration, add `--only TEXT` before `--` to match part of a mutation name regardless of case. Remove it before reporting full coverage. If a change cannot affect behaviour, say so instead of adding a test for it.
5. If current behaviour looks like a bug, do not lock it in with a test. Tell the user.

For Python unittest, replace `python3 -m unittest` after the separator with `python3 "${CLAUDE_SKILL_DIR}/scripts/run_unittest.py"` and keep the test names or discovery options. Pair it with `--strict` to separate assertion failures from import errors, early exits during test loading, runtime errors and runs with no active tests. An imported module calling `sys.exit(0)` or `sys.exit(1)` before a result is inconclusive. A hard process exit such as `os._exit` bypasses the adapter.

Inspect the failure output. Some runners report both import errors and assertion failures with exit 1. Only a relevant test failure demonstrates coverage.

If the original bytes are already back when the test command ends, both modes mark the result inconclusive (`reset: true`) regardless of exit code. Check for setup steps that regenerate the file. Run those before mutation or target the generator instead. A temporary rewrite undone before the command exits can still go unnoticed.

If the run is killed, `mutate.py --restore` puts the file back. The next run does it too. Never use `git checkout` for this: it would throw away uncommitted work.

## 2. After a Python move: was it only a move?

Make the move its own commit, with no other edits. From the top folder of the repository:

```sh
python3 "${CLAUDE_SKILL_DIR}/scripts/check_move.py" BASE_COMMIT --old shop.pricing --net tests/test_pricing.py
```

- `--old`: dotted paths that should be gone. Give one for each file that moved.
- `--net`: the tests from step 1.

An `[unverified]` result means the old module was absent from the base or Git did not pair it with a destination. Check the base and staging. If the file was split or rewritten, compare the behavior separately and report the gap.

Fix every leftover reference; do not add a re-export at the old path to silence it, unless outside code depends on that path and the user agrees. Read the files listed under "read these", including non-ignored untracked Python files. Git cannot pair an untracked destination until you stage it. If a `--net` file changed beyond imports, repeat step 1 with the new paths.

Then run the tests.

## 3. Report

Report the checks that apply. For test work, give before and after results on the same changes, independent probes and any gaps. For moves, include the move check and test result. These checks do not see query counts, transaction boundaries, lock scope, timing, logging or import side effects. If the refactor touches those, say how you compared them, or that you did not.
