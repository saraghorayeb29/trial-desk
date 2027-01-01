# trial-desk

Search clinical trials in plain English, with live results from ClinicalTrials.gov.

![A question about recruiting migraine trials near London: a short answer with numbered sources, the filters, the trials and a map](../docs/trial-desk.png)

Ask a question such as "Cystic fibrosis trials near Lyon for a 12-year-old". The page writes a short answer with numbered sources, lists the trials with the nearest open site first, and shows them on a map. A follow-up such as "Only the ones testing a drug" changes the same search. Select a trial to read its record, or ask what taking part would involve.

A broad question such as "clinical trials for IBD" matches hundreds of trials. The page then counts what they test and their phases, and asks one question to narrow them, such as Crohn disease or ulcerative colitis. Those counts come from the registry, not from the model.

The question goes to an agent. It has three tools: search the registry, read one full record, or decline. It sees what each search returns and can search again before it answers, for example when a follow-up names a blood test and not a disease. It stops after at most seven model turns. Code checks each tool call, runs the search, measures the distances and counts the trials. An answer that cites a trial no tool returned is sent back to the agent, and is not shown if it stays wrong. The loop, the answer check, the stop at the step limit and the stored conversations come from Pydantic AI Harness. Conversations are kept only in memory and deleted after an hour. The model can still misread a question or a record, so the steps and filters stay on screen, and every trial links to its official record.

The [results](#results) below test the command line, which uses an earlier prompt. The page is tested with [30 fixed conversations](../evals/conversations/PLAN.md), 89 messages in all. My first agent loop kept the search right on 75, 73 and 77 of them in three runs. The harness version got 78 in its one run so far, which is too few runs to call it better. That run was before a later change that makes the agent search again when a message narrows a long list. The written answers have not been scored. The written answers can contain small mistakes, such as saying that a trial compares a drug with a placebo when the record lists none.

## Run the web page

```
pip install -e ".[web]"
export TRIAL_DESK_OPENROUTER_KEY=...    # a free OpenRouter key
trial-desk serve                        # http://127.0.0.1:8080
```

`TRIAL_DESK_MODELS` sets the models to try in order, and `TRIAL_DESK_DAILY_CALLS` caps the model calls per day (default 50). Questions are not logged by the server, which keeps each conversation in memory for an hour. They are sent to OpenRouter and the model's provider.

## Use the command line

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

On the command line, the model never writes the answer and never writes the query. It fills in a typed plan. Code does the rest.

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
- Free text is data. Condition, drug, sponsor and country accept letters, digits and a short list of punctuation, so a question that carries `] OR AREA[...]` cannot change the query. The request quotes the sponsor and the country. It sends the condition and the drug without quotes, because quotes turn off the registry's synonym search, and the validator rejects `AND`, `OR` and `NOT` in capitals in those two fields.
- One repair attempt. When the model returns an invalid plan, it gets the validator's reason once. A second invalid plan ends the request.
- The model is a function. `model_planner(call_model)` takes any text-in, text-out call. The tests replace it, so the test suite makes no model call and no network call.

## Results

### 300 generated questions, with and without the tool

GPT-6.1 Sol, high reasoning, one run per arm on 2026-12-22, on the 240 questions whose answer is a number:

| | trial-desk | The same model, no tool |
|---|---|---|
| States the exact count | 240 of 240 (100%, CI 98.4% to 100%) | 0 of 240 (0%, CI 0% to 1.6%) |
| States a wrong count | 0 of 240 (0%, CI 0% to 1.6%) | 0 of 240 (0%, CI 0% to 1.6%) |
| Gives no number | 0 of 240 (0%, CI 0% to 1.6%) | 240 of 240 (100%, CI 98.4% to 100%) |

On the 60 questions that should be refused, trial-desk refused 60 with the right reason (100%, CI 94.0% to 100%), none with a wrong reason, and answered none. The intervals are Wilson 95% intervals.

**The model without the tool.** It cannot look anything up, so I expected no exact counts. There were no invented ones either: no reply gives a number, not even an estimate. With no stated number there is nothing within 10% and no size of error to report. This is one model with a prompt that offers "I do not know" as an acceptable answer. I did not test a prompt that leaves that out, or an older model, so the result does not show that models in general do not invent registry counts. It does mean that this test gives no evidence that the tool prevented an invented number. The tool's guarantee comes from its design, because the model never writes the number.

**Plans.** The planner wrote the exact expected plan for 227 of 240 (94.6%, CI 91.0% to 96.8%). In the other 13 it named the same condition or drug in other words, such as "CHF" for "Congestive Heart Failure", and the count was still equal. That was partly luck. When I searched for the two names alone, without the other filters, 8 of the 13 pairs gave different counts. "IPF" gives 934 studies and "Idiopathic Pulmonary Fibrosis" gives 646, for example. The other filters had reduced both searches to the same few studies.

**Why 100% is optimistic.**

- The questions come from sampled plans, not from users. 220 of the 240 contain every name exactly as the plan has it, and all 90 questions with a sponsor call it the sponsor. A real user is less exact.
- The registry's count depends on the word used for the disease. "Low blood pressure" gives 614 interventional studies started by the end of 2020, and "hypotension" gives 532. Before the freeze, 15 questions that used such a different name were rewritten with the plan's name, because the label would not have been the answer to the question as worded. If I had kept them and the tool had missed all 15, the score would be 225 of 240 (94%). The tool does not warn a user about this.
- No question asks for two conditions at once, which is where the planner disagreed with my labels in the earlier test below.
- One run per arm does not show how much the answers vary.

**How the questions were made.** Code looked up random NCT numbers and built 240 count plans from the real records it found, with one to four filters each, and each plan returns at least one study. The plan is the label. Gemini 4 Neon turned each plan into a question in one of five styles (clinician, patient, analyst, terse, misspelled) and wrote 20 questions for each refusal reason. Claude, working as my coding agent, then read all 300 against their plans. No question had dropped or added a filter. 43 were changed: 18 sampled plans were swapped because a question could not express them clearly, 15 questions got the plan's disease name as described above, and 12 refusal questions were redone because they repeated a topic, could be read as answerable, or had another fault. Two of the 43 had two of these changes. I committed the questions, the plan and the scoring code before the first planner call (`c26630e`), and the planner prompt and the validator did not change before the run. Both changed slightly afterwards: the prompt now says that a list is sorted by size, and the validator rejects search operators.

**How the answers were scored.** The expected plan and the planner's plan ran against the live registry one straight after the other, all within 24 seconds, and both counts are saved with their time. There were 300 planner calls with no repair call and 240 calls without the tool. The true counts run from 1 to 54,281, with a median of 66.5. `evals/generated/PLAN.md` has the frozen plan.

### Earlier results: 42 original and 60 held-out questions

I wrote these questions and labels by hand, and they score the plan only. Exact plan match means that every field is equal, with text compared without case. An earlier version also gave credit for names on a synonym list, such as T2DM and type 2 diabetes. I removed that score, because the registry returned different counts for 17 of the 18 pairs I checked. "Type 2 diabetes" gives 12,180 studies and "T2DM" gives 1,030.

| Question set | Planner | Exact plan match |
|---|---|---|
| Original 42 | Keyword rules, no model | 16 of 42 (38%) |
| Original 42 | GPT-6.2 Sol, first prompt | 37 of 42 (88%) |
| Original 42 | GPT-6.2 Sol, revised prompt | 40 of 42 (95%) |
| Original 42 | GPT-6.1 Sol, revised prompt | 40 of 42 (95%, CI 84% to 99%) |
| Held-out 60 | GPT-6.1 Sol, revised prompt | 55 of 60 (92%, CI 82% to 96%) |

I added three lines to the prompt after reading the first run's five misses, so the later scores on the original 42 are optimistic. That is why I wrote the 60 held-out questions and froze them before their run (`evals/HELDOUT_PLAN.md`). Held-out minus original is -3.6 points for GPT-6.1 Sol (Newcombe 95% CI -13.9 to +8.4). GPT-6.2 Sol was not available on the endpoint used for the later runs, so those use GPT-6.1 Sol.

Three of the five held-out misses name the same disease in other words ("NSCLC", "leukaemia"). The other two ask for two conditions at once ("both COPD and heart failure"). I labelled them as refusals because a plan has one condition field. The model wrote "COPD and heart failure" into that field, and the registry reads that as both, so its answer is arguably right and my label is the weak part. I did not change the label.

The full reports, with the plan for every question, are in `evals/results/`.

### Rerun

The earlier sets, with an OpenAI-compatible key, any Responses or chat completions endpoint, or a Hermes Agent install with a ChatGPT Codex login:

```
trial-desk eval --planner model --save evals/results/my-model.json                    # OPENAI_API_KEY, TRIAL_DESK_MODEL
trial-desk eval --planner model --backend api --cases evals/heldout.jsonl --save evals/results/my-model-heldout.json
trial-desk eval --planner model --backend hermes --save evals/results/my-model.json   # TRIAL_DESK_MODEL, TRIAL_DESK_REASONING
python evals/compare.py evals/results/my-model.json evals/cases.jsonl evals/results/my-model-heldout.json evals/heldout.jsonl
```

`--backend api` reads `TRIAL_DESK_API_BASE_URL`, `TRIAL_DESK_API_KEY`, `TRIAL_DESK_API_KEY_HEADER` (default `Authorization`, sent as a bearer token), `TRIAL_DESK_API_TYPE` (`responses` or `chat_completions`), `TRIAL_DESK_MODEL` and `TRIAL_DESK_REASONING`. Each question is one model call, plus one repair call for each invalid plan. The 300 questions use the same variables:

```
python evals/generated/score.py               # every score above from the saved results, no network
python evals/generated/run_arms.py planner    # then `alone` and `counts`; saved answers are skipped, so move results/ away first
```

## What I would do next in a real deployment

- Collect real user questions and label them. My 102 are my guess at what users ask, and the 300 are a model's.
- Tell the user when another common name for the disease gives a different count.
- Decide with the data owner what the condition search should match. `query.cond` searches synonyms, and a clinical team may want an exact term.
- Log each plan and request, and review the refused and failed ones every week.

## Run it

Python 3.11 or later. The command line has no runtime dependencies. The page needs the `web` extra.

```
pip install -e ".[test]"
pytest -q                               # 157 tests, no network
trial-desk eval --planner keyword       # the baseline table above
trial-desk ask "List the top 3 completed trials for malaria"
trial-desk check-gold                   # 33 live registry calls; add --cases evals/heldout.jsonl for 47 more
```

## Layout

| File | Content |
|---|---|
| `trial_desk/plan.py` | The `Plan` type and its validator |
| `trial_desk/planner.py` | The prompt, the model planner and the keyword baseline |
| `trial_desk/registry.py` | Plan to API request, retries, response parsing |
| `trial_desk/service.py` | `ask`: plan, run, render, refuse or fail |
| `trial_desk/evaluate.py` | Scoring against the labelled questions |
| `trial_desk/agent.py` | The agent of the page: its instructions, its tools, the checks on its answer and the stored conversations |
| `trial_desk/assistant.py` | The filters of the page, and short answers about given records |
| `trial_desk/web.py`, `trial_desk/static/` | The web server, its request limits and the page |
| `trial_desk/cli.py` | The command line and the three model backends |
| `evals/cases.jsonl` | The 42 labelled questions |
| `evals/heldout.jsonl`, `evals/HELDOUT_PLAN.md` | The 60 held-out questions and the plan frozen before their run |
| `evals/compare.py` | Intervals, refusal breakdown and misses for two saved reports |
| `evals/results/` | The saved report of each planner run on the 42 and the 60 |
| `evals/generated/` | The 300 questions: `PLAN.md`, `make_questions.py`, `run_arms.py`, `score.py`, every draft and review note, and the saved results of both arms |

## Data

The service reads the public ClinicalTrials.gov API, version 2, from the U.S. National Library of Medicine. The repository stores the counts and the NCT numbers behind the 300 questions, and no study records. This tool is not medical advice.

## Sources

- U.S. National Library of Medicine. ClinicalTrials.gov API, version 2. [clinicaltrials.gov/data-api/api](https://clinicaltrials.gov/data-api/api).
