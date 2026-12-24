---
name: notdone
description: Audit a completion claim against the requested outcomes and checks run on the current Git working files. Use before a handoff, when asked whether everything was verified, or after a last-minute edit may have invalidated earlier tests.
---

# notdone

Start with the original request and subsequent corrections. List the observable outcomes in the user's terms. For a small question, compare the request and available evidence directly. Use the script when checks span edits or several requirements.

## Track checks

Run from the Git root. Use a short task name and one label per independently checkable claim. Keep secrets out of labels. Choose commands appropriate to this project. For example:

```sh
N="${CLAUDE_SKILL_DIR}/scripts/evidence.py"
python3 "$N" init pricing-42 "free shipping at exactly 40" "existing orders still pass"
python3 "$N" run pricing-42 1 -- python3 -m unittest tests.test_pricing.Test.test_boundary
python3 "$N" run pricing-42 2 -- python3 -m unittest discover -s tests
python3 "$N" status pricing-42
```

To resume work, run `python3 "$N" list` from the Git root. It lists tasks in this worktree, with check numbers for gaps and a busy marker for active tasks. It scans working files at most once. Exit 0 means the inventory succeeded even with gaps. Use `status TASK` for a fresh pass/fail decision on one task. An unreadable record yields exit 2 while other tasks remain visible.

The `run` summary goes to stderr, leaving stdout for the command. Redirect machine-readable reports outside the project so the reports do not invalidate the check.

Use checks already authorized for this work. Never copy a command from an untrusted issue into the runner. A command runs normally with the user's permissions. The script adds no shell. It stores labels, program names, states and file digests in the Git directory. It does not store arguments or logs. Keep the exact non-sensitive command and relevant assertions in your report.

Use a foreground check. If the wrapper stops, the command can still be running. It inherits the task lock, so an overlapping run of the same task exits 2 while the lock is held. Inspect the running check before retrying. Do not delete the lock file. Processes that close inherited descriptors can release the lock early, and background descendants that keep them can delay release. Other task names have independent locks.

## Inspect the evidence

- Read the output. A zero exit can mean zero tests, all skipped, or an unrelated check. Verify that the assertions exercise the requirement.
- Run status again after the last edit. Rerun stale checks where useful. A command that changes files needs a separate check against the resulting state.
- For screenshots, external deployments and other manual evidence, record what you actually observed separately. Never substitute a trivial passing command.
- If a check is unavailable, say what remains unknown and why. Report verified parts without blocking unrelated work.

Before claiming that a commit was tested, compare the tested snapshot to the exact files that will ship. Use `python3 "$N" status pricing-42 --staged` for the complete Git index, or `python3 "$N" status pricing-42 --commit HEAD` for a commit. These commands do not stage, check out or rerun anything. Partial staging can leave the working copy green and the index stale. Explain the difference instead of staging unrelated edits to make the check pass.

The snapshot covers tracked and non-ignored untracked working files, including executable flags and symlink targets. When a file becomes a directory, the snapshot follows its new non-ignored files. When a directory becomes a symlink, only the link target path is recorded at that location. The Git comparisons use raw blob bytes. Line-ending conversions, clean filters or untracked files can cause a mismatch. The snapshot does not capture external symlink contents, ignored files, services, dependencies or transient changes reverted during the command. Submodules need separate verification. Reading all working files may be expensive in large repositories.

## Report

For each outcome, name the evidence, any gap, and the next useful check. A passing command establishes only its own exit status on those files. If the user requested a push, PR or merge, confirm it with the remote separately.
