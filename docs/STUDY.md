# Evaluation study and methodological audit

This document records the committed CLI evaluations for `trial-desk`, the empirical defects identified during a live-API audit on 2026-12-26, and the code and scoring fixes applied afterward.

## Scientific scope

`trial-desk` separates language parsing from registry execution: a language model produces a typed `Plan`, Python validates it and calls the ClinicalTrials.gov API v2, and Python renders `totalCount` and study metadata directly from the HTTP JSON response.

Two claims should be kept distinct:

1. **Software invariant.** In the CLI, the model never writes a user-facing count. That property holds by construction in `trial_desk/service.py` and does not require a benchmark run to verify.
2. **Empirical measurement.** The committed benchmarks test single-turn English-to-JSON slot-filling accuracy on synthetic and author-written queries, with one run per arm (`n = 1`), no recorded temperature or seed, and no pinned ClinicalTrials.gov snapshot. They do not establish hallucination prevention or real-world clinical search accuracy.

## 300 generated questions (`evals/generated/`)

GPT-6.1 Sol (high reasoning, Responses API, one run per arm on 2026-12-22, using the frozen prompt blob `2ad24ee7b0b1d9269b48ad07016ffd35ac623d2a` prior to the `list-04` prompt update):

| Metric (240 answerable count questions) | trial-desk | Same model, no tool |
|---|---|---|
| Exact live registry count | 240 of 240 (100.0%, CI 98.4% to 100.0%) | 0 of 240 (0.0%, CI 0.0% to 1.6%) |
| Wrong count stated | 0 of 240 (0.0%, CI 0.0% to 1.6%) | 0 of 240 (0.0%, CI 0.0% to 1.6%) |
| No count stated (refused or declined) | 0 of 240 (0.0%, CI 0.0% to 1.6%) | 240 of 240 (100.0%, CI 98.4% to 100.0%) |
| Exact plan match | 227 of 240 (94.6%, CI 91.0% to 96.8%) | n/a |
| Terminology mismatch (diagnostic, not credited) | 13 of 240 (5.4%, CI 3.2% to 9.0%) | n/a |

On the 60 refusal questions, `trial-desk` refused 60 of 60 with the expected refusal reason (100.0%, Wilson 95% CI 94.0% to 100.0%). All intervals are Wilson 95% intervals.

### Methodological limits of the 300-question benchmark

**1. Pre-freeze oracle-conditioned curation (33 of 240 answerable items, 13.8%; 12 of 60 refusals, 20.0%).**
`evals/generated/review.jsonl` records 45 edits across 43 unique items (two items, `g-050` and `g-109`, were edited twice) before the benchmark was frozen in commit `c26630e`:

- 18 sampled plans were swapped out before drafting because real ClinicalTrials.gov records contained non-disease terms (for example `Bioequivalence`, `Functional Outcomes`, `Safety Issues`, `Elderly`), multi-condition entries (`COPD Asthma`), or record typos (`Type1 Diabetes Mellitus`, `Trizepatide`, `Liver Cirrhoses`).
- 15 answerable questions were rewritten after checking the live ClinicalTrials.gov count oracle because natural clinical or lay disease names returned a different count from the sampled plan (for example `g-050` "low blood pressure" rewritten to "hypotension", `g-102` "PCa" to "Prostate Cancer", `g-109` "NASH" to "Non-alcoholic Steatohepatitis", `g-182` "non-small cell lung cancer" to "NSCLC", and `g-222` "brain cancer" to "Cancer of the Brain").
- 12 of 60 refusal items (20.0%) were rewritten for topic repetition, ambiguity, or domain faults.

Although this curation occurred before any planner call, conditioning on the live ClinicalTrials.gov count oracle removed every natural-synonym failure from the answerable set before evaluation while retaining items whose alternate wording happened to produce the same count.

**2. Verbatim filter overlap (220 of 240 answerable items, 91.7%) and structural omissions.**
`evals/generated/make_questions.py` instructed the writer model (`gemini-4-neon`) to state every filter, add no other filter, keep drug/sponsor/country names, and specify explicit start years. As a result:

- 220 of 240 answerable questions (91.7%) contain every text filter value verbatim (case-insensitive).
- Interventions appear verbatim in 51 of 51 items (100%), countries in 67 of 67 (100%), sponsors in 90 of 90 (100%, with 86 using the word "sponsor" and 4 misspelled items using "lead sponser"), and conditions in 158 of 178 (88.8%, where 10 of the 20 non-verbatim conditions are single-letter typos in the misspelled style).
- All 240 answerable questions test `count`; 0 test `list` or `limit`.
- 8 of 240 plans have 5 filter fields (both `start_from` and `start_to` alongside three other filters), rather than the "one to four" described in `evals/generated/PLAN.md`. Two plans (`g-191`, `g-224`) have future `start_to` upper bounds (2027 and 2028).
- 43 of 69 status filters are `COMPLETED`, while only 4 are `RECRUITING`. There are 0 multi-status queries, 1 multi-phase query, 0 multi-condition queries, and 0 prompt-injection cases.

**3. Narrow-filter collisions in the 13 `same_count_other_plan` cases.**
An earlier version of the write-up claimed there were no coincidences among the 13 answerable items where the planner produced a different plan but the same live count. Live queries against ClinicalTrials.gov API v2 on 2026-12-26 (`dataTimestamp: 2026-12-22T10:00:05`) for the bare condition or intervention terms falsified that claim: 8 of the 13 pairs return different bare counts and collided only because extra filters shrank the result set.

| Case | Eval count | Expected term (bare count) | Planner term (bare count) | Bare diff | Extra filters collapsing count |
|---|---:|---|---:|---:|---|
| `g-057` | 3 | `Idiopathic Pulmonary Fibrosis` (646) | `IPF` (934) | +288 | Sponsor + 2016 to 2018 |
| `g-151` | 10 | `Congestive Heart Failure` (7,443) | `CHF` (7,539) | +96 | Japan + PHASE1 |
| `g-195` | 4 | `Peg-filgrastim` (492) | `Pegfilgrastim` (430) | -62 | TERMINATED + INTERVENTIONAL + 2016 |
| `g-194` | 10 | `Hypertriglyceridemia` (377) | `high triglycerides` (436) | +59 | Ionis Pharmaceuticals + INTERVENTIONAL |
| `g-011` | 812 | `Cancer of Breast` (17,108) | `breast cancer` (17,134) | +26 | Italy + INTERVENTIONAL |
| `g-218` | 11 | `Human Immunodeficiency Virus` (10,246) | `HIV` (10,228) | -18 | Erasmus MC + Netherlands + INTERVENTIONAL |
| `g-129` | 1 | `Obstetrical Complication of Anesthesia` (11) | `obstetrical complications of anesthesia` (12) | +1 | China + INTERVENTIONAL + 2012 to 2016 |
| `g-207` | 1 | `Hair Pulling` (50) | `trichotillomania` (49) | -1 | Inositol + United States |

Four of the 13 cases have count = 1, and 9 of 13 have count <= 11. Across all 240 answerable items, 32 (13.3%) have count = 1 and 80 (33.3%) have count <= 10.

**4. Degenerate no-tool baseline (240 of 240 declines).**
The no-tool prompt (`evals/generated/run_arms.py`) explicitly instructed the model: "If you do not know the number, say that you do not know. That is an acceptable answer" and provided `COUNT: unknown`. GPT-6.1 Sol declined all 240 answerable questions (`alone.jsonl`) with zero numeric estimates, and the no-tool arm was not run on the 60 refusal questions. Because the prompt invited abstention on an unanswerable live-registry question, this baseline does not test hallucination prevention.

## Hand-written sets: 42 original and 60 held-out questions

Both sets score the parsed `Plan` against author-written labels without executing live registry counts:

| Question set | Planner | Exact plan match | Terminology mismatch (diagnostic, not credited) |
|---|---|---:|---:|
| Original 42 | Keyword rules, no model | 16 of 42 (38.1%) | 4 of 42 (9.5%) |
| Original 42 | GPT-6.2 Sol, first prompt | 37 of 42 (88.1%) | 1 of 42 (2.4%) |
| Original 42 | GPT-6.2 Sol, revised prompt (v2) | 40 of 42 (95.2%) | 1 of 42 (2.4%) |
| Original 42 | GPT-6.1 Sol, revised prompt (v2) | 40 of 42 (95.2%, CI 84.2% to 98.7%) | 1 of 42 (2.4%) |
| Held-out 60 | GPT-6.1 Sol, revised prompt (v2) | 55 of 60 (91.7%, CI 81.9% to 96.4%) | 3 of 60 (5.0%) |

For GPT-6.1 Sol (v2 prompt), held-out minus original exact plan match is -3.6 percentage points (Newcombe 95% CI -13.9% to +8.4%). The held-out run required 61 model calls for 60 questions, meaning one repair call occurred; per-item repair logs were not recorded in the saved JSON report.

Three caveats apply to these sets:

- **Prompt tuning on the original 42.** Commit `92657a2` added three lines to `PROMPT` matching three of the five misses from the first GPT-6.2 Sol run (`phrasing-06`, `inject-02`, `inject-04`), raising the score from 37 of 42 to 40 of 42. The held-out 60 was frozen before its run (`341bf0b`), but was written by the same author afterward with matching tags and proportions, so it is an in-distribution held-out check rather than an out-of-distribution test.
- **Hidden specification on `list-04`.** Every frontier run (`gpt-6.2-sol-high`, `gpt-6.2-sol-high-v2`, `gpt-6.1-sol-high-v2-original`) refused `list-04` ("Give me the biggest completed studies of tuberculosis") as `unsupported_question`. That refusal was rational under the v2 prompt because the prompt never disclosed that `list` sorts by `EnrollmentCount:desc` (`trial_desk/registry.py`). The prompt in `trial_desk/planner.py` now documents `EnrollmentCount:desc` explicitly for future runs. The committed historical reports remain unchanged.
- **Multi-condition refusal labels (`h-refuse-11`, `h-refuse-12`).** Two held-out items ("both COPD and heart failure" and "type 2 diabetes and chronic kidney disease together") were labelled `unsupported_question`. GPT-6.1 Sol placed those strings in `condition`, which ClinicalTrials.gov executes as an intersection (227 and 291 live studies respectively).

## Falsification and removal of `SYNONYMS` / `equivalent_plan_match`

Commit `341bf0b` introduced a `SYNONYMS` table in `trial_desk/evaluate.py` claiming each group listed names that `query.cond` or `query.intr` treat as the same search term, and credited those misses under `equivalent_plan_match`.

Live queries against ClinicalTrials.gov API v2 on 2026-12-26 (`dataTimestamp: 2026-12-22T10:00:05`) falsified that claim on 17 of 18 tested pairs:

| Term A (`query.cond`) | Count A | Term B (`query.cond`) | Count B | Abs diff | Rel error |
|---|---:|---|---:|---:|---:|
| `Alzheimer's disease` | 4,333 | `Alzheimers` | 180 | -4,153 | 95.85% |
| `type 2 diabetes` | 12,180 | `T2DM` | 1,030 | -11,150 | 91.54% |
| `myocardial infarction` | 3,948 | `MI` | 564 | -3,384 | 85.71% |
| `rheumatoid arthritis` | 3,834 | `RA` | 1,069 | -2,765 | 72.12% |
| `ulcerative colitis` | 1,952 | `UC` | 683 | -1,269 | 65.01% |
| `long COVID` | 749 | `post-COVID-19 condition` | 1,434 | +685 | 47.77% |
| `Parkinson's disease` | 4,042 | `Parkinson disease` | 5,130 | +1,088 | 21.21% |
| `chronic obstructive pulmonary disease` | 6,513 | `COPD` | 5,628 | -885 | 13.59% |
| `systemic lupus erythematosus` | 1,522 | `SLE` | 1,355 | -167 | 10.97% |
| `hepatitis C` | 2,577 | `HCV` | 2,648 | +71 | 2.68% |
| `non-small cell lung cancer` | 8,732 | `NSCLC` | 8,933 | +201 | 2.25% |
| `myocardial infarction` | 3,948 | `heart attack` | 4,009 | +61 | 1.52% |
| `Alzheimer's disease` | 4,333 | `Alzheimer disease` | 4,376 | +43 | 0.98% |
| `hypertension` | 12,717 | `high blood pressure` | 12,825 | +108 | 0.84% |
| `Crohn's disease` | 2,129 | `Crohn Disease` | 2,138 | +9 | 0.42% |
| `cystic fibrosis` | 1,795 | `mucoviscidosis` | 1,791 | -4 | 0.22% |
| `type 2 diabetes` | 12,180 | `Type 2 Diabetes Mellitus` | 12,155 | -25 | 0.21% |
| `leukemia` | 9,862 | `leukaemia` | 9,862 | 0 | 0.00% |

Three of the four misses previously credited by `equivalent_plan_match` across the original 42 and held-out 60 return different live counts:

- `phrasing-04`: `type 2 diabetes` = 888 versus `Type 2 Diabetes Mellitus` = 887 (diff -1).
- `h-count-07`: `non-small cell lung cancer` = 1,045 versus `NSCLC` = 1,051 (diff +6).
- `h-phrasing-01`: `non-small cell lung cancer` = 1,323 versus `NSCLC` = 1,397 (diff +74, 5.6% error).
- `h-count-11`: `leukemia` = 50 versus `leukaemia` = 50 (diff 0, the sole exact match).

Accordingly, `SYNONYMS` and `equivalent_plan_match` have been removed from `trial_desk/evaluate.py`, `evals/compare.py`, and `evals/generated/score.py`. Scoring now reports `exact_plan_match` as the only match metric and `terminology_mismatch` as an uncredited diagnostic count of misses where every non-terminology field matches and only populated `condition` or `intervention` text differs.

## Quoting accuracy and Essie boolean operator guard

Earlier documentation stated that all four free-text fields were quoted in the registry request. In `trial_desk/registry.py`, only `sponsor` (`AREA[LeadSponsorName]"..."`) and `country` (`AREA[LocationCountry]"..."`) are quoted. `condition` and `intervention` are passed unquoted to `query.cond` and `query.intr` so ClinicalTrials.gov preserves its default condition and intervention search rather than exact-phrase-only matching (quoting `"type 2 diabetes"` drops the live count from 12,180 to 11,643).

Because `SAFE_TEXT` permits uppercase ASCII words, unquoted `query.cond` previously allowed Essie boolean operators to execute live against ClinicalTrials.gov (verified on 2026-12-26: `asthma` = 5,343, `gout` = 412, `asthma OR gout` = 5,745, `asthma NOT gout` = 5,333). `trial_desk/plan.py` and `trial_desk/registry.py` now reject standalone uppercase `AND`, `OR`, and `NOT` in `condition` and `intervention` via `ESSIE_OPERATORS`, while retaining `SAFE_TEXT` character validation across all four text fields.

## Reproducibility and open limitations

- **Live API drift.** ClinicalTrials.gov updates on ordinary business days, and committed count logs did not record `/api/v2/version` (`apiVersion`, `dataTimestamp`). Offline scoring via `evals/generated/score.py` and `evals/compare.py` is deterministic; live reruns against the API are not permanently invariant.
- **Unresolved lexical sensitivity.** `trial-desk` does not canonicalize disease terms (for example through MeSH) or warn the user when common clinical aliases return materially different study counts. Addressing terminology sensitivity and evaluating multi-turn conversational behavior remain open problems outside the current CLI scope.
