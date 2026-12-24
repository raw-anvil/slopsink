# The recorded run

Two versions of a release-note skill, [before](../before/release-note/SKILL.md) and [after](../after/release-note/SKILL.md), on the two requests in [cases.json](../cases.json). Three runs each. Claude Sonnet 5.6 (`claude-sonnet-5-6`) wrote and judged, on Claude Code 2.1.358.

- `old/` and `new/`: every document as it came out, with its time and cost
- [verdicts.json](verdicts.json): every score, the problems the judge named, and which side each version was on
- [triggers.json](triggers.json): the after version fired on 2 of 2 runs for both requests that should trigger it, and 0 of 2 for both that should not, next to this repository's two skills

The transcripts are left out because they contain local paths.

**What we changed along the way.** A first judging pass returned only 1 readable verdict out of 12, because the prompt showed scores as text and the script accepted only numbers. We fixed the script and judged the same 12 documents again. The requests, the facts and both skills were not changed after seeing results.

To print the table again, for free:

```sh
python3 skills/tastetest/scripts/tastetest.py show examples/tastetest/results/verdicts.json
```

To repeat the run, from the top of the repository, for about $0.80:

```sh
T=skills/tastetest/scripts/tastetest.py
C=examples/tastetest/cases.json
python3 $T make --skill examples/tastetest/before/release-note --cases $C --out /tmp/tt/old --runs 3
python3 $T make --skill examples/tastetest/after/release-note --cases $C --out /tmp/tt/new --runs 3
python3 $T judge /tmp/tt/old /tmp/tt/new --cases $C --out /tmp/tt/verdicts.json
```

Expect different numbers. Six pairs are few.
