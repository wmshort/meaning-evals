# Handoff

The project record. Read this first in a new session; it is kept current at the point work
stops, not at the point it starts.

**Last updated:** 11 December 2026

---

## What this is

Meaning Evals measures whether a language model, used as a judge, can tell when an answer
departs in meaning from the governing text it was meant to follow — a policy, a piece of
official guidance, a set of rules.

Version 1 is finished and public. Version 2 is open as a pull request and not yet runnable
end to end.

## Where it stands

**v1 (tag the tree before working on v2).** 108 items from twelve GOV.UK passages, six
truth-conditional mechanisms, four judges run twice. Three of four judges found every
divergence and raised no false alarm on any of the 48 near-miss twins. The task saturated.

**v2.** Branch `v2-pragmatic-mechanisms`, pull request #1. The code is written and the
design is settled. Nothing has been generated, labelled or judged.

### Done

- Schema: three tiers, fifteen mechanisms, two registers, five item kinds, annotator and
  overlap on labels, arm and description on judge results.
- Prompts: ten templates, including separate closed-arm and open-arm judge prompts and a
  neutral system prompt for the unprompted arm.
- `build.py`: seventeen items per passage across two generators.
- `judge.py`: both arms, resuming across arms.
- `overlap.py`: stratified subset selection for partial double-labelling.
- `worksheet.py`, `gold.py`: per-annotator worksheets and import.
- `config.py`, `config.toml`, `cli.py`: wired through.
- `ruff`, `ruff format` and `mypy` clean on `src/`.

### Not done

- **Tests: 111 pass, 69 fail.** All on changed signatures and on assertions encoding v1
  behaviour. PR #1 has the breakdown by file and cause. This is the first job.
- **No CI.** The repository has no workflows, so nothing runs the suite automatically. A
  minimal workflow running `ruff check`, `ruff format --check`, `mypy` and `pytest` would be
  worth adding while the suite is knowingly broken.
- **Scoring.** Tier and register aggregation, agreement on the overlap subset only, and a
  materiality false-alarm rate reported apart from the twin rate. Left deliberately until
  real labels exist.
- **Data.** No passages, no items, no labels.
- Scoring, as above. Everything else in this list is now in the repository.

## What to do next, in order

1. **Fix the 69 tests.** Start with `tests/builders.py` (already updated for the new required
   fields) and work outward. The two `test_schema.py` failures encode v1 deliberately and
   should be rewritten to assert fifteen mechanisms and two per tier, not patched.
2. **Confirm six URLs** — help with court fees, time off for dependants, appealing a school
   place, food business registration, urgent passports, Universal Credit hardship. Fourteen
   of twenty are already confirmed.
3. **Extract `passages.jsonl`:** 48 passages — twelve reused from v1, twenty new GOV.UK,
   sixteen NHS. Each 100–230 words, self-contained, with source URL and retrieval date.
4. **Assign six mechanisms per passage**, two from each tier, by what the passage can
   actually support. A passage with no enumerated set does not get exhaustivity implicature
   however neatly that would balance the design.
5. **`build --faithful-only`**, then check all 48 faithful answers against their passages
   before generating the other 768 items. A wrong faithful answer contaminates every item
   derived from it.
6. **Build the rest**, write both worksheets, label, freeze.

### The gate

Gold labels frozen by **23 January 2027**. Everything after it is mechanical; everything
before it depends on a second annotator being found. If it slips, the schedule slips.

## Decisions taken — do not reopen without reason

| # | Decision |
| --- | --- |
| 1 | Three tiers; the tier is the independent variable |
| 2 | Fifteen mechanisms; the v1 six keep their names and string values |
| 3 | Second register is NHS patient information, under the Open Government Licence |
| 4 | 48 passages: 12 anchor, 20 new GOV.UK, 16 NHS |
| 5 | Fresh answers for the anchor passages — v1's items are public and may be in training data |
| 6 | Two generators; at least one must be a model no judge uses (enforced in config) |
| 7 | Closed and open judging arms |
| 8 | Closed-arm prompt gives definition **and** diagnostic question |
| 9 | Partial double-labelling: a stratified 25% overlap, the rest single-labelled |
| 10 | Overlap subset recomputed from the items, never stored |
| 11 | Four topic exclusions on the NHS group (see `ETHICS.md`) |
| 12 | NHS divergent items gated on request; GOV.UK half open under CC BY 4.0 |

## Open questions — these need the project owner

1. **Who is the second annotator?** Blocks step 6. About five hours of work, not twenty.
2. **Which second generator?** `claude-haiku-5-5` is a placeholder meeting the constraint. A
   weak generator writing unconvincing tier-3 divergences would depress exactly the
   mechanisms the study is about.
3. **API budget.** 816 items across two generators, then four judges × two arms × two runs
   = 6,528 judge calls.
4. **Does the open arm run on every item, or a subset?** It doubles the judge spend.

## Running it

```sh
uv sync
uv run meaning-evals build --faithful-only
uv run meaning-evals build
uv run meaning-evals worksheet --annotator wms
uv run meaning-evals worksheet --annotator <second> --overlap-only
uv run meaning-evals import-gold <export.json> --annotator wms
uv run meaning-evals import-gold <export.json> --annotator <second> --overlap-only
uv run meaning-evals judge
uv run meaning-evals score
uv run meaning-evals report
```

Keys come from the environment only. Scoring and reporting need no key.

## Files worth knowing

| Path | What it holds |
| --- | --- |
| `src/meaning_evals/schema.py` | Every record, and `MECHANISM_TEXT` — the single source for the manual and the judge prompt |
| `src/meaning_evals/overlap.py` | Which items both annotators label, and why it is computed rather than stored |
| `prompts/divergent.txt` | Rewritten for v2; its v1 instruction was wrong for tiers 2 and 3 |
| `prompts/unprompted*.txt` | The arm that breaks if the study's purpose reaches the model |
| `MECHANISMS.md` | The labelling manual: nine tier 2 and 3 mechanisms, each with its diagnostic question and materiality floor. Must agree with `MECHANISM_TEXT` in `schema.py` |
| `PASSAGES.md` | The passage specification: composition, selection criteria, the 20 GOV.UK candidates, generation and labelling protocol |
| `MIGRATION.md` | What v2 breaks and why there is no migration script |
| `ETHICS.md` | The recorded decision on the NHS passage group |
| `writing/post-1-saturation.md` | Draft write-up of the v1 result, unpublished |

## Things that would be easy to get wrong

- **The unprompted arm.** Any mention of mechanisms, divergence or evaluation in its prompt
  or system prompt destroys it. There is a check for this; keep it.
- **`divergent.txt` for tiers 2 and 3.** A tier 2 or 3 divergence must leave every sentence
  true of the guidance. A prompt that demands a change to what the answer states produces
  tier 1 items wearing tier 3 labels, and nothing downstream will notice.
- **Distractors.** They must fall short of a mechanism's floor. Over-shooting turns them into
  divergent items and silently corrupts the one arm that tests whether a judge respects a
  threshold.
- **Adjudication order.** Agreement is computed and recorded *before* disagreements are
  settled. The pre-adjudication figure is the reliability figure; both are published.
