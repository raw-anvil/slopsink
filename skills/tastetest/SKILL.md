---
name: tastetest
description: Find out whether an edit to a skill made it better. Runs the old and new version on the same requests and has a judge compare the results without knowing which is which. Use when changing, tuning or comparing versions of a skill, or when asked whether a skill edit helped or whether a skill triggers when it should.
---

# tastetest

Compare two versions of a skill on the same requests, judged blind. Needs the `claude` CLI, Python 3.10+, and git for `--ref`. Skills that make HTML also need Node 22+ and Chrome.

**This spends the user's money.** One comparison is `cases x runs x 2` generations plus as many verdicts. Before starting, tell the user the number of runs and the cap (`--max-usd` for each, default $1), and wait for a yes.

## Steps

1. **Write the cases** before editing the skill, if you can. Two to five requests that look like real use:

   ```json
   {"cases": [{"id": "breaking", "output": "notes.md",
     "prompt": "Write release notes for ... (all the facts, inline)",
     "facts": ["Python 3.9 is now the minimum"]}]}
   ```

   Put every fact in the prompt, so that the judge can tell what was invented. Do not hint at what the new version does better. Do not use the skill's own examples as cases.

   The default criteria suit written documents. For other output, add `"criteria": {"key": "question the judge answers"}` next to `"cases"`. Keep one called `correct`.

2. **Make both sides.** Use one model for both. Keep results outside the repository.

   ```sh
   T="${CLAUDE_SKILL_DIR}/scripts/tastetest.py"
   python3 "$T" make --skill path/to/skill --ref main --cases cases.json --out /tmp/tt/old
   python3 "$T" make --skill path/to/skill            --cases cases.json --out /tmp/tt/new
   ```

   Without `--ref`, the folder is used as it is on disk. Two folders work as well as two commits. If a line says "skill NOT used", that result is not about the skill.

3. **Judge.**

   ```sh
   python3 "$T" judge /tmp/tt/old /tmp/tt/new --cases cases.json --out /tmp/tt/verdicts.json
   ```

   Each pair is judged twice with the sides swapped.

4. **Read the results, not only the table.** Open both versions of the pairs that were lost or split, and the `why` and `problems` in the verdicts file.

5. **Report** the table, the cost, what got worse, and how many pairs it rests on.

If the `description` changed, also check that the skill still triggers. `--rivals` adds other skills to compete with:

```sh
python3 "$T" triggers --skill path/to/skill --cases triggers.json --rivals path/to/skills --out /tmp/tt/triggers
```

`triggers.json` is a list of `{"query": "...", "should_trigger": true}`. Include near misses that should not trigger.

## Reading the numbers

- With a handful of pairs, half a point is noise. Say "no clear difference" when that is what it shows.
- If `correct` went down, the new version is not better, whatever else went up.
- If swapping the sides often changes the verdict, the two versions are close or the judge cannot tell.
- Once you have edited the skill in response to a case, that case no longer proves much. Confirm with cases you have not looked at.

## Limits

The runs leave out the user's settings, CLAUDE.md, connectors and other skills. They are not a sandbox: the skill runs as the user. Read a skill you did not write before testing it, and add `--tools ...,Bash` only if you trust it.
