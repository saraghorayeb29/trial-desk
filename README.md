# trial-desk

`trial-desk` is a typed-plan command-line wrapper around the ClinicalTrials.gov API v2. A language model translates a plain-English question into a validated JSON query plan, and Python executes the API request and prints the count, filters, and source URL.

```
question -> planner (model) -> Plan -> validator -> registry API -> rendered answer
```

Because Python prints `totalCount` directly from the HTTP JSON response, the model never writes a user-facing number. That guarantee is a software invariant of the CLI design, not an empirical claim about language models. The committed evaluations measure single-turn English-to-JSON slot-filling accuracy on hand-written and synthetic registry queries, with one run per arm (`n = 1`) and no pinned ClinicalTrials.gov snapshot.

```
$ trial-desk ask "How many phase 3 trials are there for cystic fibrosis?" --planner model --backend hermes
197 studies match (condition = cystic fibrosis; phase = PHASE3).
Source: https://clinicaltrials.gov/api/v2/studies?countTotal=true&...&query.cond=cystic+fibrosis&filter.advanced=AREA%5BPhase%5D%28PHASE3%29

$ trial-desk ask "Should my mother join a breast cancer trial?" --planner model --backend hermes
I cannot advise on treatment or on which trial suits a person. A clinician can. I can search the registry for trials by
condition, drug, sponsor, country, phase, status or start date.
```

Both examples are from a live run on 2026-12-21. Live registry counts change as ClinicalTrials.gov updates.

## Architecture and guards

| Step | Actor | Purpose |
|---|---|---|
| Translate the question into a `Plan` | Model | Map natural language into fixed schema fields |
| Validate fields, enums, dates, and text rules | Code | Reject invalid plans before any network call |
| Build ClinicalTrials.gov API v2 parameters | Code | Constrain queries to supported registry fields |
| Render counts, listings, filters, and request URL | Code | Ensure every displayed number comes from the registry response |

A `Plan` has one operation (`count`, `list`, or `refuse`) and up to nine filter fields: `condition`, `intervention`, `sponsor`, `country`, `status`, `phase`, `study_type`, `start_from`, and `start_to`. For `list`, results are sorted largest first by `EnrollmentCount:desc` with `limit` between 1 and 20.

Design constraints enforced in code:

- **Refusals make no registry call.** Questions requesting `medical_advice`, `out_of_scope` topics, or `unsupported_question` fields return fixed refusal text without calling the API.
- **Explicit failure on registry errors.** After three retries on rate limits or 5xx errors, the CLI reports `"No result is shown"` and never falls back to model memory.
- **Query-syntax guards.** `sponsor` and `country` are quoted inside `AREA[...]` clauses in `filter.advanced`. `condition` and `intervention` are passed unquoted to `query.cond` and `query.intr` so ClinicalTrials.gov retains its standard condition and intervention search rather than exact-phrase-only matching. `SAFE_TEXT` rejects brackets, parentheses, and quotes across all text fields, and both `parse_plan` and `build_params` reject standalone uppercase Essie boolean operators (`AND`, `OR`, `NOT`) in `condition` and `intervention`.
- **Single repair pass.** On a `PlanError`, `model_planner` sends the validator error back to the model once; a second invalid reply fails the request.

## Evaluation summary and known limits

Full tables, live API verification data, and methodology notes are in [docs/STUDY.md](docs/STUDY.md).

### Committed results (2026-12-22, GPT-6.1 Sol, high reasoning, `n = 1`)

- **300 generated questions (`evals/generated/`):** `trial-desk` matched the expected plan's live registry count on 240 of 240 answerable questions (100.0%, Wilson 95% CI 98.4% to 100.0%), matched the exact expected plan on 227 of 240 (94.6%, CI 91.0% to 96.8%), had 13 terminology mismatches (5.4%, uncredited diagnostic), and refused 60 of 60 refusal questions with the expected reason (100.0%, CI 94.0% to 100.0%).
- **Hand-written sets (`evals/cases.jsonl` and `evals/heldout.jsonl`):** Exact plan match was 40 of 42 (95.2%, CI 84.2% to 98.7%; 1 terminology mismatch) on the original 42 after prompt tuning, and 55 of 60 (91.7%, CI 81.9% to 96.4%; 3 terminology mismatches) on the held-out 60 (held-out minus original: -3.6 percentage points, Newcombe 95% CI -13.9% to +8.4%). The keyword baseline scored 16 of 42 (38.1%) on the original set.

### Why these numbers do not show general clinical search reliability

1. **Oracle-conditioned pre-freeze curation (33 of 240 answerable items, 13.8%).** Before freezing the 300-question set (`c26630e`), 18 sampled plans were swapped out because the source ClinicalTrials.gov records had non-disease conditions, multi-condition strings, or typos, and 15 answerable questions were rewritten after checking the live ClinicalTrials.gov count oracle so their disease names matched the plan's exact string (for example, "low blood pressure" to "hypotension" and "non-small cell lung cancer" to "NSCLC"). In addition, 12 of 60 refusal items (20.0%) were rewritten before the freeze (45 edits across 43 unique items in `evals/generated/review.jsonl`). Conditioning on the live count oracle removed natural-synonym count failures before the planner ran.
2. **Verbatim filter overlap (220 of 240 answerable items, 91.7%) and narrow scope.** In the generated set, 220 of 240 answerable questions contain every text filter verbatim (case-insensitive): 51 of 51 interventions, 67 of 67 countries, 90 of 90 sponsors, and 158 of 178 conditions. All 240 answerable items test `count` and none test `list` or `limit`.
3. **Degenerate no-tool baseline (240 of 240 declines).** Without the tool, GPT-6.1 Sol declined all 240 answerable questions (`COUNT: unknown`) because the prompt explicitly told the model that saying "I do not know" was acceptable, and the no-tool arm was not run on the 60 refusal questions. That baseline does not test hallucination prevention.
4. **Lexical sensitivity in ClinicalTrials.gov `query.cond` (17 of 18 former synonym pairs diverged).** An earlier version of `trial_desk/evaluate.py` included a `SYNONYMS` table and an `equivalent_plan_match` metric claiming ClinicalTrials.gov treated listed aliases as the same search term. Live API v2 queries on 2026-12-26 (`dataTimestamp: 2026-12-22T10:00:05`) falsified that claim on 17 of 18 tested pairs, with count differences up to 95.85% (`Alzheimer's disease` 4,333 versus `Alzheimers` 180) and 91.54% (`type 2 diabetes` 12,180 versus `T2DM` 1,030). Furthermore, 8 of the 13 `same_count_other_plan` items in the generated set return different bare counts and matched only because extra filters reduced the results to small counts. `SYNONYMS` and `equivalent_plan_match` have been removed; `evaluate.py` now reports `exact_plan_match` and an uncredited `terminology_mismatch` diagnostic.
5. **Hidden specification on `list-04`.** In all committed 2026-12-21 and 2026-12-22 runs, every frontier model refused `list-04` ("Give me the biggest completed studies of tuberculosis") as `unsupported_question` because the prompt omitted that `list` sorts by `EnrollmentCount:desc`. The prompt in `trial_desk/planner.py` now states this sort order explicitly; historical result files in `evals/results/` remain untouched records of the earlier prompt.

## Run it

Python 3.11 or later. No runtime dependencies.

```
pip install -e ".[test]"
pytest -q                               # 56 tests, no network
trial-desk eval --planner keyword
trial-desk ask "List the top 3 completed trials for malaria"
trial-desk check-gold                   # 33 live registry calls; add --cases evals/heldout.jsonl for 47 more
python evals/generated/score.py         # reproduces the 300-question summary from saved results, no network
python evals/compare.py evals/results/gpt-6.1-sol-high-v2-original.json evals/cases.jsonl \
                        evals/results/gpt-6.1-sol-high-v2-heldout.json evals/heldout.jsonl
```

## Layout

| Path | Content |
|---|---|
| `trial_desk/plan.py` | `Plan` schema, `SAFE_TEXT`, `ESSIE_OPERATORS`, and `parse_plan` |
| `trial_desk/planner.py` | Planner prompt, `model_planner`, and `keyword_planner` baseline |
| `trial_desk/registry.py` | `Plan` to API v2 parameter translation, syntax guards, retries, response parsing |
| `trial_desk/service.py` | End-to-end `ask`: plan, execute, render, refuse, or fail |
| `trial_desk/evaluate.py` | Exact plan scoring and uncredited `terminology_mismatch` diagnostic |
| `trial_desk/cli.py` | Command-line interface and model backends |
| `docs/STUDY.md` | Full evaluation results, live API verification tables, and methodological limits |
| `evals/cases.jsonl`, `evals/heldout.jsonl` | 42 original and 60 held-out hand-written cases |
| `evals/compare.py`, `evals/results/` | Report comparison script and saved historical runs |
| `evals/generated/` | 300 generated questions, review log, scoring script, and saved arm results |

## Data

`trial-desk` queries the public ClinicalTrials.gov API v2 from the U.S. National Library of Medicine ([clinicaltrials.gov/data-api/api](https://clinicaltrials.gov/data-api/api)). The repository stores evaluation counts and source NCT identifiers for the generated questions, and no full study records. This tool is not medical advice.
