# Trial Desk

Ask about clinical trials in plain English and see the answer, the trials and a map. The data comes live from ClinicalTrials.gov.

[Try it](https://saraghorayeb.dev/trial-desk/)

![Recruiting migraine trials near London: a short answer with numbered sources, the filters, the list of trials and a map](docs/trial-desk.png)

You can ask for "cystic fibrosis trials near Lyon for a 12-year-old", then follow up with "only the ones testing a drug". The nearest open sites come first, and trials that do not accept that age are left out. If a question is too broad, the page shows what the trials cover and asks one question to narrow them down.

## How it works

The question goes to an agent with tools to search the registry and read a full trial record. It looks at what each search returns, and it can search again with other words or filters before it answers. The page shows each step as it happens.

Code checks every tool call and runs the search, so the list, the totals and the distances come from the registry data and not from the model. The agent has to look at trials before it answers, and an answer that cites a trial it did not see is not shown.

The model can still misread a question, so the filters stay on screen and you can edit them. The page does not give medical advice.

## Testing

I tested the command line version on generated questions whose answers can be checked against the registry. This shows that the search is correct when the question is clear, but real questions are often less precise. I have not evaluated the web page or the free models yet. The [design and test results](docs/STUDY.md) are documented separately.

## Run it

You need Python 3.11 and a free [OpenRouter](https://openrouter.ai/keys) key.

```bash
pip install -e .
export TRIAL_DESK_OPENROUTER_KEY=your-key
trial-desk serve        # http://127.0.0.1:8080
```
