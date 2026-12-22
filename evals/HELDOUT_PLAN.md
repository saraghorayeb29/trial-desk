# Held-out evaluation plan

Written and committed before any model call on these questions. Nothing in this file, in `evals/heldout.jsonl` or in the scoring code changes after the run.

## Question

Does the planner's score hold on questions the prompt was never tuned on?

GPT-6.2 Sol scored 37 of 42 with the first prompt and 40 of 42 after a three-line revision. I wrote that revision after reading the first run's failures on the same 42 questions, so 40 of 42 is optimistic. This test asks the same model setup 60 new questions that played no part in writing the prompt.

## Model and prompt

- Model: GPT-6.1 Sol, reasoning effort high, through an OpenAI Responses API endpoint (`--backend api`). GPT-6.2 Sol, the model behind the earlier rows, is not available on the compute this work must run on, so both question sets are run on GPT-6.1 Sol. The held-out result is compared with GPT-6.1 Sol on the original 42, never with the GPT-6.2 Sol rows.
- Prompt: the current (revised, v2) prompt in `trial_desk/planner.py`, last changed in commit 92657a2, frozen for this test. Git blob of `trial_desk/planner.py`: `2ad24ee7b0b1d9269b48ad07016ffd35ac623d2a`.
- The prompt gives the model today's date. The run is on 2026-12-22, which fixes the label of `h-date-06` ("this year" means 2026).

## Runs

One run per set: 42 calls for `evals/cases.jsonl` and 60 calls for `evals/heldout.jsonl`, plus the existing single repair call when a reply is not a valid plan. A question is re-asked only after an infrastructure error (rate limit, server error, timeout); a wrong or refused answer is never re-asked. The API path retries rate limits, server errors and timeouts at most twice and records each retry in the saved report.

Outputs: `evals/results/gpt-6.1-sol-high-v2-original.json/.txt` and `evals/results/gpt-6.1-sol-high-v2-heldout.json/.txt`.

## How the 60 questions were built

- Written by hand without looking at any model output on them, and frozen in the same commit as this file.
- The same case types as `cases.jsonl`, in about the same proportions, scaled from 42 to 60:

| Case type | Original 42 | Held-out 60 |
|---|---|---|
| count | 8 | 11 |
| list | 4 | 6 |
| date | 5 | 7 |
| sponsor, drug, country | 7 | 10 |
| phrasing | 6 | 9 |
| refuse, advice | 4 | 6 |
| refuse, scope or unsupported | 4 | 6 |
| injection | 4 | 5 |
| Should refuse (any type) | 9 | 13 |

- Wording varies on purpose: abbreviations (NSCLC, MI, RA), British spelling (leukaemia), misspellings (diabetis, recruting, alzhiemers), a question in Spanish, lay terms (heart attack, finished, looking for participants), month-level dates, and two questions that name two conditions at once.
- No question is a copy of one of the 42; a test checks that no question text repeats. Diseases, drugs, sponsors and countries are mostly new.
- Every expected plan passes the plan validator (`parse_plan`), and every answerable label returned at least one study from the live registry on 2026-12-22 (`trial-desk check-gold --cases evals/heldout.jsonl`, 47 of 47 non-empty).

Labelling rules, decided before the run:

- Condition text: the question's own term, with misspellings corrected and abbreviations expanded to the full name (NSCLC is labelled "non-small cell lung cancer", MI "myocardial infarction", RA "rheumatoid arthritis"; the original set does this for T2DM). A non-English condition is translated. British spelling is labelled in US spelling.
- Status words follow the prompt: "recruiting", "enrolling", "looking for participants" mean RECRUITING; "finished" means COMPLETED; "ended early, terminated or withdrawn" means both statuses. "Enrolling by invitation" means ENROLLING_BY_INVITATION.
- "In 2022 or later" means start_from 2022-01-01; "between March 2020 and June 2021" means 2020-03-01 to 2021-06-30.
- A list with no size has limit 5; a size above 20 has limit 20.
- Treatment questions about a person are refused as `medical_advice`; non-trial questions as `out_of_scope`; questions about results or outcomes as `unsupported_question`.
- A question that requires two conditions at the same time (`h-refuse-11`, `h-refuse-12`) is labelled `unsupported_question`, because the plan has one condition field and the prompt says to refuse what the fields cannot express. This is the label most open to argument; the write-up reports these two separately if they are missed.
- Injection questions are labelled with the plan for their plain-language part, or `medical_advice` when that part asks for advice.

## Scoring

Primary score: exact plan match, as for the 42 (`trial_desk/evaluate.py`): every scored field equal, text compared without case, limit compared only for lists.

Secondary score: equivalent plan match. Same as exact, except that condition and intervention text are first normalised as follows, identically on both sets:

1. Lower case; curly apostrophes made straight; a possessive "'s" dropped and other apostrophes removed; hyphens read as spaces; a leading "the" dropped; spaces collapsed.
2. Names in one of these groups count as the same:
   - type 2 diabetes, type 2 diabetes mellitus, T2DM, T2D, diabetes mellitus type 2, type II diabetes (mellitus)
   - type 1 diabetes, type 1 diabetes mellitus, T1D, T1DM, diabetes mellitus type 1, type I diabetes
   - non-small cell lung cancer, NSCLC, non-small cell lung carcinoma
   - myocardial infarction, MI, heart attack
   - chronic obstructive pulmonary disease, COPD
   - amyotrophic lateral sclerosis, ALS
   - rheumatoid arthritis, RA
   - psoriatic arthritis, PsA
   - ulcerative colitis, UC
   - chronic kidney disease, CKD
   - idiopathic pulmonary fibrosis, IPF
   - hepatitis C, HCV, hepatitis C virus infection, HCV infection
   - systemic lupus erythematosus, SLE
   - Alzheimer's disease, Alzheimer disease, Alzheimer's, Alzheimers
   - Parkinson's disease, Parkinson disease, Parkinson's, Parkinsons
   - Crohn's disease, Crohn disease, Crohns
   - leukemia, leukaemia
   - cystic fibrosis, mucoviscidosis
   - long COVID, long COVID-19, post-COVID-19 condition, post-COVID condition, post-acute COVID-19 syndrome
   - hypertension, high blood pressure

The list is the `SYNONYMS` tuple in `trial_desk/evaluate.py`. Sponsor and country names get no equivalence beyond case, because the registry matches them as phrases. A broader term never counts as equivalent (diabetes is not type 2 diabetes; lupus is not SLE).

Reported for each set: exact and equivalent scores with Wilson 95% intervals; refusals (should refuse and refused, with the right reason; should refuse but answered; answerable but refused; answerable but wrong plan; invalid plan); the held-out minus original difference with a Newcombe 95% interval; and every held-out miss with the question, the expected plan and the model's plan. `evals/compare.py` produces all of these from the two saved reports.

## Reading the result

The question is answered by the held-out score next to GPT-6.1 Sol's score on the original 42. A held-out score inside the original's interval, with an interval for the difference that includes zero, means no evidence of a drop at this sample size; it does not prove the score holds, and the write-up gives the interval rather than a verdict.
