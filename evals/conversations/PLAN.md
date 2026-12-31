# Conversations test

Written and committed before the agent saw any of these conversations, except that the opening of c01 is a follow-up that failed on the live page and led to the agent design.

**Question.** How often does the agent keep the search right over several turns, and are its written answers true to the trial records?

**Conversations.** 30 conversations with 89 user messages, written by my coding agent (Claude) to look like real use: new terms, places, dropped filters, changes of topic, questions about one trial, requests for advice, off-topic messages, typos and broad questions. The messages are fixed in advance. Each turn gets the agent's own earlier answers and filters, as on the page, so an early mistake carries forward.

**Score for each turn.** Code compares the final filters, the trial that was read, or the refusal with the expected result in `conversations.jsonl`. A list of texts means that any of them is right. `may` lists filters that are acceptable but not needed. A turn is right only when every expected filter is there and no other filter is added. A conversation is right when all its turns are right.

**Score for the written answers.** A different model checks each claim in an answer against the tool results the agent had, and a person or the coding agent reads every claim it flags.

**Runs.** Three passes with the free models that the page uses. A message is asked again only when the model service or the registry fails. If an expected result turns out to be wrong, both the original and the corrected score are reported, with the reason.

**Limits.** Scripted users cannot react to an odd answer. The messages and the expected results come from one author and not from real visitors.
