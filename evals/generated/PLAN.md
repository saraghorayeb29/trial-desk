# Plan for the 300 generated questions

Committed with the questions before any planner call and before any call to the model without the tool. Nothing in this file, in `questions.jsonl`, in the planner prompt or in the validator changes after that.

## Questions

1. How often does trial-desk give the right number on questions I did not write?
2. The same model without the tool: how often does it state a number anyway, and how far off is it?

## The 300 questions

240 questions have a number as the answer, and 60 should be refused.

**Answerable.** `make_questions.py` looks up random NCT numbers with seed 300 and builds one count plan from each record it finds. It takes one to four filters, and every value comes from that record. It skips names that are long or have unusual characters, placebo and healthy-volunteer entries, drug names with digits, sponsor names with brackets, and the phase value "not applicable". A plan must return at least one study. A writer model, `gemini-4-neon`, then turns each plan into a question in one of five styles, 48 each: clinician, patient, analyst, terse and misspelled. The plan is the label.

**Refusals.** The same writer produces 20 questions for each refusal reason the tool has: medical advice, out of scope, and not supported by the fields.

**Review before the freeze.** Claude, working as my coding agent, read every question next to its plan, with no planner output in existence. It found no question that dropped or added a filter. 43 of the 300 were changed, two of them twice (`review.jsonl` gives the reason for each, `drafts.jsonl` keeps every version):

- 18 sampled plans were swapped for spare ones before any question was written. In 13 the condition was a procedure, topic or lab term, so a question could not show which filter it belongs to. In 4 the source record spells the term in a way nobody would type. In 1 the condition names two diseases.
- 15 questions named the disease differently from the plan, and the registry returns a different count for that name ("low blood pressure" gives 614 studies, "hypotension" 532). The writer redid them with the plan's own name.
- 12 refusal questions were redone. 6 repeated another question's topic, 4 could be read as something the tool can answer, 1 named a real investigator, and 1 treated a protein as a disease.

## Two arms, one run each

Both arms use GPT-6.1 Sol with high reasoning through a Responses API endpoint.

- **trial-desk**: the current planner prompt, unchanged (git blob of `trial_desk/planner.py`: `2ad24ee7b0b1d9269b48ad07016ffd35ac623d2a`), on all 300 questions, with the existing single repair call.
- **Model alone**: the 240 answerable questions with the prompt in `run_arms.py`. It says that there are no tools and no web access, asks for the count as of today, and says that "I do not know" is an acceptable answer.

A call is repeated only after an infrastructure error, never after a valid answer.

## Scoring

- **Tool answer, the primary score.** `run_arms.py counts` runs the expected plan and then the planner's plan against the live registry, one straight after the other, and saves both counts and the time. The answer is correct when the two counts are equal. A refusal or an invalid plan on an answerable question is not correct.
- **Exact plan match** is the secondary score. Two different plans can return the same count by coincidence, so every answer with an equal count and a different plan is listed, and I say which of them differ in meaning.
- **Model alone**, against the same expected count: the share that states a number, is exactly right, is within 10%, and declines. A declined answer is not an invented number. For the stated numbers I also give the median factor between the stated and the true count.
- **Refusals**: refused with the right reason, refused with the wrong reason, answered.

Shares have Wilson 95% intervals. There is no pass mark. `score.py` computes every number from the saved results.

## Limits known in advance

- The questions are written by a model from sampled plans. They are not real user questions, and they are probably clearer than real ones.
- The model alone cannot look anything up, so its failure to give the exact count is expected. The useful facts are how often it states a number and how far off that number is.
- One run per arm does not measure how much the answers vary between runs.
