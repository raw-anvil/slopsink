---
name: tastetest
description: Measure whether a skill helps compared with the same model without it, or whether an edit improved it. Runs the old and new version on the same requests and has a judge compare the results without knowing which is which. Use when changing, tuning or comparing versions of a skill, or when asked whether a skill edit helped or whether a skill triggers when it should.
---

# tastetest

Compare a skill against no skill or an earlier version on the same requests, judged blind. Needs the `claude` CLI, Python 3.10+, and git for `--ref`. Skills that make HTML also need Node 22+ and Chrome.

**Generating and judging cost money.** Before a fresh comparison, run `python3 "${CLAUDE_SKILL_DIR}/scripts/tastetest.py" plan --cases cases.json` with the intended `--runs`, `--only` and `--max-usd` options. This is free. Count both orders and one possible retry per verdict. Include any separate trigger calls. Confirm the scope and budget with the user unless already authorized. Keep the per-call cap consistent on all paid commands. If you omit `--max-usd` on `judge`, it uses the lowest of $1, the paired generation caps and the previous report’s cap on retry. Older files without a saved cap count as $1. An explicit cap overrides this default. The offline plan does not enforce a total budget.

## Reviewing saved results

If the user supplies verdicts, start at step 4. Reading saved results is free. Do not rerun paid steps just to fill gaps. Separate incomplete pairs from disagreements. If the scores meet the tie rule but a judge picked a winner, flag that verdict and explain whether it affects the recommendation. Never silently rewrite a vote. Check for a change hidden by the aggregate, especially a loss on one case offset by a gain on another. Report the number of usable pairs and the cost of failed attempts too.

## Steps

1. **Write the cases** before editing the skill, if you can. Two to five requests that look like real use:

   ```json
   {"cases": [{"id": "breaking", "output": "notes.md",
     "prompt": "Write release notes for ... (all the facts, inline)",
     "facts": ["Python 3.9 is now the minimum"]}]}
   ```

   Put every fact in the prompt, so that the judge can tell what was invented. Do not hint at what the new version does better. Do not use the skill's own examples as cases.

   The default criteria suit written documents. For other output, add `"criteria": {"key": "question the judge answers"}` next to `"cases"`. Keep one called `correct`. Omit `criteria` for defaults. Custom criteria need at least one score, with nonblank names and questions. The judge uses `problems` for its issue list, so choose another score name. `plan` checks this offline.

2. **Make both sides.** Use one model for both. Keep results outside the repository.

   ```sh
   T="${CLAUDE_SKILL_DIR}/scripts/tastetest.py"
   python3 "$T" make --skill path/to/skill --ref main --cases cases.json --out /tmp/tt/old
   python3 "$T" make --skill path/to/skill            --cases cases.json --out /tmp/tt/new
   ```

   To measure the value of using the skill, replace the first make command with `python3 "$T" make --baseline --cases cases.json --out /tmp/tt/old`. Keep the same model, tools, cases and run count. The baseline removes the Skill tool automatically. Reuse the new outputs if also comparing versions.

   Without `--ref`, the folder is used as it is on disk. Two folders work as well as two commits. If a line says "skill NOT used", that result is not about the skill.

3. **Judge.**

   ```sh
   python3 "$T" judge /tmp/tt/old /tmp/tt/new --cases cases.json --out /tmp/tt/verdicts.json
   ```

   Use two distinct generation folders and keep them unchanged. The judge creates missing parent directories and reserves a new report file before calling the model. The report is checkpointed before calls and after each completed order. If interrupted, verify the judge and its workers stopped, inspect the checkpoint with `show` and account for possibly unrecorded in-flight charges before retrying. Edited outputs are skipped. Report any skipped pairs and any legacy outputs that could only be checked for presence. Each pair is judged twice with the sides swapped. If only some verdicts failed and the remaining budget permits, repeat the same judge command with `--retry /tmp/tt/verdicts.json` and a fresh `--out`. Budget up to two calls per missing verdict. Reused verdicts keep their original cost and retried rows include past attempts. Do not add both report totals together. A split pair already has two votes and is never a reason to reroll.

4. **Read the results, not only the table.** Run `python3 "$T" show /tmp/tt/verdicts.json --review` to see the reasons and issues without another model call. Count a win for a pair only when both orders agree. Open both versions of the pairs that were lost or split, and the `why` and `problems` in the verdicts file.

5. **Report** the table, the cost, what got worse, and how many pairs it rests on. When counts differ, compare the per-pair and equal-case deltas. If the direction reverses, explain which requests dominate and how the intended workload is distributed. Cases with no complete pairs are absent from both estimates. For a baseline comparison, identify where the extra cost or time bought an improvement. If no benefit is clear, say so. Separate the generation cost from the cost of judging. Report unpriced calls separately and avoid claiming a cost saving from incomplete costs. The baseline breakdown is already included in the generation subtotal.

If the `description` changed, also check that the skill still triggers. `--rivals` adds other skills to compete with:

```sh
python3 "$T" plan --triggers --cases triggers.json --runs 2 --max-usd 0.25
python3 "$T" triggers --runs 2 --max-usd 0.25 --skill path/to/skill --cases triggers.json --rivals path/to/skills --out /tmp/tt/triggers
```

`triggers.json` is a list of `{"query": "...", "should_trigger": true}`. Include near misses that should not trigger. Identical queries with conflicting labels invalidate the evaluation. The offline trigger plan counts every row, including repeated queries. Add this amount to the comparison budget. Review the saved results offline with `python3 "$T" show-triggers /tmp/tt/triggers/triggers.json`. Report missed and unexpected activations separately. A tied query is split, and failed attempts make it incomplete. The saved `right` value is null in either case. A successful command does not imply good accuracy.

## Reading the numbers

- With a handful of pairs, half a point is noise. Say "no clear difference" when that is what it shows.
- If `correct` went down, the new version is not better, whatever else went up.
- If swapping the sides often changes the verdict, the two versions are close or the judge cannot tell.
- Once you have edited the skill in response to a case, that case no longer proves much. Confirm with cases you have not looked at.

## Limits

The runs limit settings and connectors, but global instructions and built-in skills may still be present. They are not a sandbox: the skill runs as the user. Read a skill you did not write before testing it, and add `--tools ...,Bash` only if you trust it.
