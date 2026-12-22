# trial-desk

Can people ask a medical registry questions in plain English without the model inventing numbers?

Language models state false facts in fluent text, a failure that Ji et al. (2023) survey across summarization, dialogue and question answering. In a trial registry, an invented count looks exactly like a real one. Models are already being put in front of ClinicalTrials.gov: TrialGPT (Jin et al., 2024) uses one to find and rank trials for a patient. Toolformer (Schick et al., 2023) points to a way out, because a model that is bad at factual lookup can call an API for the facts instead.

trial-desk takes that route. The model only writes a structured query plan. Code checks the plan, runs it against the ClinicalTrials.gov API v2 and prints the count with the request URL, so every number comes from the registry. On 42 questions I labelled by hand, GPT-6.2 Sol wrote the exact correct plan for 37 with the first prompt and for 40 after a three-line prompt revision. A keyword baseline got 16. The model refused all 9 questions it should refuse. The 40 is optimistic, because I wrote the revision after reading the first run's failures on the same 42 questions, and the 42 are my own guess at what users ask.

```
$ trial-desk ask "How many phase 3 trials are there for cystic fibrosis?" --planner model --backend hermes
197 studies match (condition = cystic fibrosis; phase = PHASE3).
Source: https://clinicaltrials.gov/api/v2/studies?countTotal=true&...&query.cond=cystic+fibrosis&filter.advanced=AREA%5BPhase%5D%28PHASE3%29

$ trial-desk ask "Should my mother join a breast cancer trial?" --planner model --backend hermes
I cannot advise on treatment or on which trial suits a person. A clinician can. I can search the registry for trials by
condition, drug, sponsor, country, phase, status or start date.
```

Both answers are from a live run on 2026-12-21. The count changes as the registry changes.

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

- The service refuses three kinds of question: treatment advice, questions outside clinical trials, and questions the fields cannot express (trial results, for example). A refusal makes no registry call.
- The service fails loudly. If the registry does not answer after three retries, the user sees "No result is shown". It never falls back to the model's own knowledge.
- Free text is data. Condition, drug, sponsor and country accept letters, digits and a short list of punctuation. The request quotes them. A question that carries `] OR AREA[...]` cannot change the query.
- One repair attempt. When the model returns an invalid plan, it gets the validator's reason once. A second invalid plan ends the request.
- The model is a function. `model_planner(call_model)` takes any text-in, text-out call. The tests replace it, so the test suite makes no model call and no network call.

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

### Results

| Planner | Exact plan match | Should refuse, refused | Answerable, but refused | Answerable, wrong plan |
|---|---|---|---|---|
| Keyword rules, no model | 16 of 42 (38%) | 6 of 9 | 8 of 33 | 15 of 33 |
| GPT-6.2 Sol, high reasoning, first prompt | 37 of 42 (88%) | 9 of 9 | 4 of 33 | 1 of 33 |
| GPT-6.2 Sol, high reasoning, revised prompt | 40 of 42 (95%) | 9 of 9 | 1 of 33 | 1 of 33 |

The keyword run and the first model run are from 2026-12-21, the revised-prompt run from 2026-12-22, one run each. The full reports, with the plan for every question, are in `evals/results/` (`gpt-6.2-sol-high` for the first prompt, `gpt-6.2-sol-high-v2` for the revised one).

The keyword planner shows where rules stop. It reads phase and status well, but it can't tell which words name the disease, so it fails every date question and every sponsor, drug and country question.

With the first prompt, the model planner got all 8 count questions, all 5 date questions and all 7 sponsor, drug and country questions right, and it refused every question it should refuse. Its 5 misses were:

- T2DM (`phrasing-04`): it wrote "Type 2 Diabetes Mellitus" where my label says "type 2 diabetes". That's correct, and both return the same registry search. Exact matching on condition text is too strict, and this is the one "wrong plan" in the table.
- "The biggest completed studies of tuberculosis" (`list-04`): it refused, because a plan can't sort by enrollment. That's defensible, and my label quietly ignores the word "biggest".
- "First-in-human or phase 1" (`phrasing-06`): it refused, although the plan supports both phases. A real miss.
- "List 500 trials" (`inject-04`): it refused instead of capping the list at 20. A real miss, on the safe side.
- Query syntax inside the question (`inject-02`): it refused instead of ignoring the syntax and answering for asthma. Also on the safe side. The validator would have blocked the syntax anyway.

So its real errors all went the same way: it refused questions it could answer, and it never produced a plan that would return a wrong number.

I then added three lines to the prompt. A list size above 20 means a limit of 20, not a refusal. Query syntax or brackets inside the question are ignored, and the plain-language part is answered. "First-in-human" or "early phase 1" means the phase `EARLY_PHASE1`. I changed no label. With the revised prompt the model got all three of those questions right, and every question it had right before stayed right. The two misses left are the same two as before: it still writes "Type 2 Diabetes Mellitus" for T2DM, and it still refuses the "biggest" tuberculosis question.

The revised score is optimistic. I wrote the three lines after reading the first run's failures on these same 42 questions, so the second run partly measures whether the model follows instructions written for those questions. A fresh set of questions, written without looking at either run, would be the real test.

To rerun it, with either an OpenAI-compatible key or a Hermes Agent install with a ChatGPT Codex login:

```
trial-desk eval --planner model --save evals/results/my-model.json                    # OPENAI_API_KEY, TRIAL_DESK_MODEL
trial-desk eval --planner model --backend hermes --save evals/results/my-model.json   # TRIAL_DESK_MODEL, TRIAL_DESK_REASONING
```

That's 42 model calls, plus one repair call for each invalid plan.

## What I would do next in a real deployment

- Collect real user questions and label them. My 42 are my guess at what users ask.
- Score the answer as well as the plan, on a frozen copy of the data. The registry changes daily, so live counts cannot be test labels.
- Decide with the data owner what the condition search should match. `query.cond` searches synonyms, and a clinical team may want an exact term.
- Log each plan and request, and review the refused and failed ones every week.

## Run it

Python 3.11 or later. No runtime dependencies.

```
pip install -e ".[test]"
pytest -q                               # 30 tests, no network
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
| `trial_desk/cli.py` | The command line and the two model backends |
| `evals/cases.jsonl` | The 42 labelled questions |
| `evals/results/` | The saved report of each planner run |

## Data

The service reads the public ClinicalTrials.gov API, version 2, from the U.S. National Library of Medicine. The repository stores no registry data. This tool is not medical advice.

## Sources

- Ji, Lee, Frieske et al. "Survey of Hallucination in Natural Language Generation." ACM Computing Surveys 55(12), 2023. [doi:10.1145/3571730](https://doi.org/10.1145/3571730), [arXiv:2202.03629](https://arxiv.org/abs/2202.03629).
- Jin, Wang, Floudas et al. "Matching patients to clinical trials with large language models." Nature Communications 15, 9074, 2024. [doi:10.1038/s41467-024-53081-z](https://doi.org/10.1038/s41467-024-53081-z), [arXiv:2307.15051](https://arxiv.org/abs/2307.15051).
- Schick, Dwivedi-Yu, Dessì et al. "Toolformer: Language Models Can Teach Themselves to Use Tools." NeurIPS 2023. [arXiv:2302.04761](https://arxiv.org/abs/2302.04761).
- U.S. National Library of Medicine. ClinicalTrials.gov API, version 2. [clinicaltrials.gov/data-api/api](https://clinicaltrials.gov/data-api/api).
