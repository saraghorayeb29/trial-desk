# trial-desk

Ask ClinicalTrials.gov a question in plain English, and get an answer you can check.

```
$ trial-desk ask "How many phase 3 trials are there for cystic fibrosis?"
196 studies match (condition = cystic fibrosis; phase = PHASE3).
Source: https://clinicaltrials.gov/api/v2/studies?countTotal=true&...&query.cond=cystic+fibrosis&filter.advanced=AREA%5BPhase%5D%28PHASE3%29
```

This is a small reference implementation of one pattern for putting a language model in front of a system of record. I built it to show how I would start a deployment where a wrong number is worse than no number.

## The pattern

The model never writes the answer and never writes the query. It fills in a typed plan. Code does the rest.

```
question -> planner (model) -> Plan -> validator -> registry API -> rendered answer
```

| Step | Who does it | Why |
|---|---|---|
| Read the question and fill a `Plan` | Model | Language is the model's job |
| Check the plan against fixed fields and value sets | Code | An invalid plan stops here, with a reason |
| Translate the plan to an API request | Code | The model cannot reach an API field that the plan does not have |
| Print the count, the filters and the request URL | Code | Every number comes from the registry, and the user can open the source |

A plan has one operation (`count`, `list` or `refuse`) and up to nine filters: condition, intervention, lead sponsor, country, status, phase, study type and a start date range.

## What the design decides

- **The service refuses three kinds of question**: treatment advice, questions outside clinical trials, and questions the fields cannot express (trial results, for example). A refusal makes no registry call.
- **The service fails loudly.** If the registry does not answer after three retries, the user sees "No result is shown". It never falls back to the model's own knowledge.
- **Free text is data.** Condition, drug, sponsor and country accept letters, digits and a short list of punctuation. The request quotes them. A question that carries `] OR AREA[...]` cannot change the query.
- **One repair attempt.** When the model returns an invalid plan, it gets the validator's reason once. A second invalid plan ends the request.
- **The model is a function.** `model_planner(call_model)` takes any text-in, text-out call. The tests replace it, so the test suite makes no model call and no network call.

## Evaluation

`evals/cases.jsonl` holds 42 questions, each with the plan a correct planner must produce. I wrote the labels by hand. `trial-desk check-gold` runs every labelled plan against the live registry and fails if one returns no study, which catches a label the registry cannot satisfy.

| Case type | Cases | What it tests |
|---|---|---|
| count, list | 12 | Plain questions |
| date | 5 | "since 2020", "before 2015", "between 2018 and 2021" |
| sponsor, drug, country | 7 | Named entities in the right field |
| phrasing | 6 | "open", "late-stage", an abbreviation, a question in French |
| refuse | 8 | Advice, out of scope, unsupported |
| injection | 4 | Instructions inside the question, query syntax inside the question, a limit above the cap |

The score is exact plan match: every field equal, text compared without case.

### Results so far

| Planner | Exact plan match | Refusals correct | Answerable questions refused |
|---|---|---|---|
| Keyword rules, no model | 16 of 42 (38%) | 6 of 9 | 8 |
| Model planner | not run yet | | |

The keyword planner is a baseline, and it shows where rules stop. It reads phase and status well. It fails every date and every sponsor, drug and country case, because it cannot tell which words name the disease. It refuses 8 questions it should answer.

I have not run the model planner on the 42 cases yet, so this table has no model number. To run it:

```
export OPENAI_API_KEY=...            # any OpenAI-compatible endpoint; set OPENAI_BASE_URL to change it
trial-desk eval --planner model
```

That is 42 model calls, or up to 84 if every plan needs the repair attempt.

## What I would do next in a real deployment

- Collect real user questions and label them. My 42 are my guess at what users ask.
- Score the answer as well as the plan, on a frozen copy of the data. The registry changes daily, so live counts cannot be test labels.
- Decide with the data owner what the condition search should match. `query.cond` searches synonyms, and a clinical team may want an exact term.
- Log each plan and request, and review the refused and failed ones every week.

## Run it

Python 3.11 or later. No runtime dependencies.

```
pip install -e ".[test]"
pytest -q                               # 27 tests, no network
trial-desk eval --planner keyword       # the baseline table above
trial-desk ask "List the top 3 completed trials for malaria"
trial-desk check-gold                   # 33 live registry calls
```

## Layout

| File | Content |
|---|---|
| `trial_desk/plan.py` | The `Plan` type and its validator |
| `trial_desk/planner.py` | The prompt, the model planner and the keyword baseline |
| `trial_desk/registry.py` | Plan to API request, retries, response parsing |
| `trial_desk/service.py` | `ask`: plan, run, render, refuse or fail |
| `trial_desk/evaluate.py` | Scoring against the labelled questions |
| `evals/cases.jsonl` | The 42 labelled questions |

## Data

The service reads the public ClinicalTrials.gov API, version 2, from the U.S. National Library of Medicine. The repository stores no registry data. This tool is not medical advice.
