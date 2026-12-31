# Trial Desk

Ask about clinical trials in plain English and see the answer, the trials and a map. The data comes live from ClinicalTrials.gov.

![Recruiting migraine trials near London: a short answer with numbered sources, the filters, the list of trials and a map](docs/trial-desk.png)

You can ask for "cystic fibrosis trials near Lyon for a 12-year-old", then follow up with "only the ones testing a drug". The nearest open sites come first, and trials that do not accept that age are left out. If a question is too broad, the page shows what the trials cover and asks one question to narrow them down.

## How it works

A language model turns the question into search filters, and code checks them and runs the search. The model then writes a short answer from the records that came back. The counts and distances come from code, and an answer that cites a trial outside those records is not shown.

The model can still misread a question, so the filters stay on screen and you can edit them. The page does not give medical advice.

## Testing

On 240 generated questions, the command line version returned the same count as the registry every time. Those questions were clearer than real ones. Before the test I reworded 15 of them, because the registry gives a different count for "low blood pressure" than for "hypotension", and the tool does not warn you about that. I have not scored the web page or the free models it uses yet. [Test results and design](docs/STUDY.md).

## Run it

You need Python 3.11 and a free [OpenRouter](https://openrouter.ai/keys) key.

```bash
pip install -e .
export TRIAL_DESK_OPENROUTER_KEY=your-key
trial-desk serve        # http://127.0.0.1:8080
```
