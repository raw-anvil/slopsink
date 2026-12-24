# Does the release-note skill help?

We ran each [request](../../cases.json) once with Claude Sonnet 5.6 alone and once with the [edited skill](../../after/release-note/SKILL.md). The same model judged each pair in both orders. Both skill runs invoked the intended skill. Both plain runs had the Skill tool removed.

| Request | Plain | With skill | Verdicts |
|---|---|---|---|
| Breaking changes | [Plain](breaking-base.md) | [With skill](breaking-skill.md) | Both tied |
| Small fix | [Plain](quiet-base.md) | [With skill](quiet-skill.md) | Plain won once, one tie |

The upgrade checklist improved fit on the breaking change. On the small fix the skill put “Nothing to do before upgrading” ahead of the only change. One judge preferred getting straight to the fix. Try making the checklist conditional, then test on fresh requests.

Across the two requests, generation cost $0.042 without the skill and $0.075 with it. Judging cost $0.101. This sample shows no consistent gain. Two pairs and a single judge model give little evidence about other tasks.

[Read the verdicts](verdicts.json) or run the following from the repository root to see the scores offline. In the saved data, old is plain and new uses the skill.

```sh
python3 skills/tastetest/scripts/tastetest.py show examples/tastetest/results/baseline/verdicts.json --review
```
