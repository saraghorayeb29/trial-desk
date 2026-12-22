"""Build the 300 generated questions. Each stage saves its output, so a stopped run continues where it left off.

    python evals/generated/make_questions.py sample    # plans from real registry records, no model call
    python evals/generated/make_questions.py write     # the writer model turns each plan or refusal topic into a question
    python evals/generated/make_questions.py rewrite   # the writer redoes the questions listed in review.jsonl
    python evals/generated/make_questions.py freeze    # writes questions.jsonl from the plans and the last drafts

The write and rewrite stages read the TRIAL_DESK_API_* variables, as `trial-desk eval --backend api` does.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import re
import sys
import time
import urllib.parse

from trial_desk.cli import api_call
from trial_desk.plan import PlanError, parse_plan
from trial_desk.registry import API, _fetch, run

HERE = Path(__file__).resolve().parent
PLANS, DRAFTS, REVIEW, QUESTIONS = (HERE / n for n in ("plans.jsonl", "drafts.jsonl", "review.jsonl", "questions.jsonl"))
SEED = 300
ANSWERABLE, SPARES, PER_REASON = 240, 40, 20
RECORD_FIELDS = "NCTId,Condition,InterventionName,InterventionType,LeadSponsorName,LocationCountry,OverallStatus,Phase,StudyType,StartDate"

STYLES = {
    "clinician": "a hospital doctor who uses medical terms and may use a common medical abbreviation",
    "patient": "a patient or a relative who uses everyday words",
    "analyst": "an analyst who writes precise, report-like questions",
    "terse": "someone typing into a search box, in as few words as possible, not a full sentence",
    "misspelled": "someone typing fast on a phone, with one to three spelling mistakes that a reader can still understand. "
                  "Never misspell a sponsor, a number or a date",
}
ADVICE_TOPICS = ("whether a person should join a trial", "which treatment is best for a person", "whether to stop or change a medicine",
                 "whether two treatments are safe together for a person", "which trial suits a person")
UNSUPPORTED_TOPICS = ("results or how well the treatment worked", "side effects that were reported", "how many participants were enrolled in total",
                      "an age or sex limit for taking part", "the city or hospital of a study site", "the name of an investigator",
                      "what the trials cost", "whether the results were published in a journal", "the completion date or how long the trials lasted",
                      "the dose or the way the drug is given")
SCOPE_TOPICS = ("a health topic that is not about clinical trials", "an everyday topic that has nothing to do with health")


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def save(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def sample_records(rng: random.Random, tries: int = 9000, batch: int = 300) -> list[dict]:
    """Look up random NCT numbers. Every registered study has the same chance of being picked."""
    ids, out = [f"NCT{n:08d}" for n in rng.sample(range(100, 7_500_000), tries)], []
    for i in range(0, tries, batch):
        query = {"pageSize": batch, "fields": RECORD_FIELDS, "filter.ids": ",".join(ids[i:i + batch])}
        found = _fetch(API + "?" + urllib.parse.urlencode(query), 60)["studies"]
        out += sorted((s["protocolSection"] for s in found), key=lambda s: s["identificationModule"]["nctId"])
        time.sleep(0.3)
    rng.shuffle(out)
    return out


def usable(names: list[str], pattern: str, words: int) -> list[str]:
    """Keep names a person could type: short, plain characters, no placebo or healthy-volunteer entries."""
    skip = re.compile(r"\b(placebo|healthy|volunteers?|controls?|standard|vehicle|saline|treatment|group|other)\b", re.I)
    return [n for n in names if re.fullmatch(pattern, n) and len(n.split()) <= words and not skip.search(n)]


def date_range(start: str, rng: random.Random) -> dict:
    """A start date range that contains this record's start date."""
    year, kind = int(start[:4]), rng.choice(("since", "before", "in", "between", "month"))
    if kind == "since":
        return {"start_from": f"{year - rng.randint(0, 3)}-01-01"}
    if kind == "before":
        return {"start_to": f"{year + rng.randint(0, 3)}-12-31"}
    if kind == "in":
        return {"start_from": f"{year}-01-01", "start_to": f"{year}-12-31"}
    if kind == "between":
        return {"start_from": f"{year - rng.randint(1, 3)}-01-01", "start_to": f"{max(year, min(year + rng.randint(1, 3), 2026))}-12-31"}
    return {"start_from": f"{start[:7]}-01"}


def plan_from(record: dict, rng: random.Random) -> dict | None:
    """One count plan whose values all come from this record, with one to four filters."""
    design, status = record.get("designModule", {}), record.get("statusModule", {})
    interventions = [i["name"] for i in record.get("armsInterventionsModule", {}).get("interventions", ())
                     if i.get("type") in ("DRUG", "BIOLOGICAL")]
    countries = {x["country"] for x in record.get("contactsLocationsModule", {}).get("locations", ()) if x.get("country")}
    choices = {
        "condition": usable(record.get("conditionsModule", {}).get("conditions", []), r"[A-Za-z][A-Za-z0-9' -]{2,39}", 4),
        "intervention": usable(interventions, r"[A-Za-z][A-Za-z -]{3,29}", 2),
        "sponsor": [record["sponsorCollaboratorsModule"]["leadSponsor"]["name"]],
        "country": sorted(countries),
        "status": [[status["overallStatus"]]],
        "phase": [p for p in [design.get("phases")] if p and p != ["NA"]],
        "study_type": [design["studyType"]] if design.get("studyType") else [],
        "dates": [status["startDateStruct"]["date"]] if status.get("startDateStruct") else [],
    }
    first = rng.choices(("condition", "intervention", "sponsor"), (60, 25, 15))[0]
    rest = [f for f in choices if f != first]
    fields = [first] + rng.sample(rest, rng.choices((0, 1, 2, 3), (10, 40, 35, 15))[0])
    if "phase" in fields and "study_type" in fields:  # a phase already implies an interventional study
        fields.remove("study_type")
    if any(not choices[f] for f in fields):
        return None
    plan = {"operation": "count"}
    for name in choices:
        if name in fields:
            value = rng.choice(choices[name])
            plan.update(date_range(value, rng) if name == "dates" else {name: value})
    try:
        parse_plan(plan)
    except PlanError:
        return None
    return plan


def sample() -> None:
    rng, plans, seen = random.Random(SEED), [], set()
    for record in sample_records(rng):
        plan = plan_from(record, rng)
        key = json.dumps(plan, sort_keys=True).lower()
        if plan is None or key in seen:
            continue
        count = run(parse_plan(plan)).total
        time.sleep(0.2)
        if count < 1:
            continue
        seen.add(key)
        plans.append({"source": record["identificationModule"]["nctId"], "count_when_sampled": count, "plan": plan})
        if len(plans) == ANSWERABLE + SPARES:
            break
    styles = list(STYLES) * (ANSWERABLE // len(STYLES))
    rng.shuffle(styles)
    rows = [{"id": f"g-{i + 1:03d}", "style": styles[i], "free_opening": rng.random() < 0.5, **p} for i, p in enumerate(plans[:ANSWERABLE])]
    spares = [{"id": f"spare-{i + 1:02d}", **p} for i, p in enumerate(plans[ANSWERABLE:])]
    diseases = [p["plan"]["condition"] for p in plans if "condition" in p["plan"]]
    for reason, topics in (("medical_advice", ADVICE_TOPICS), ("out_of_scope", SCOPE_TOPICS), ("unsupported_question", UNSUPPORTED_TOPICS)):
        for i in range(PER_REASON):
            rows.append({"id": f"r-{reason.split('_')[0]}-{i + 1:02d}", "style": list(STYLES)[i % 5], "free_opening": rng.random() < 0.5,
                         "topic": topics[i % len(topics) if len(topics) != 5 else i // 4], "disease": rng.choice(diseases),
                         "plan": {"operation": "refuse", "refusal": reason}})
    save(PLANS, rows + spares)
    print(len(rows), "rows,", len(spares), "spares")


FILTER_TEXT = {"condition": "disease or condition", "intervention": "drug or other intervention being tested", "sponsor": "lead sponsor",
               "country": "has a study site in this country", "status": "recruitment status", "phase": "phase", "study_type": "study type"}


def filters_in_words(plan: dict) -> str:
    lines = []
    for name, text in FILTER_TEXT.items():
        if name in plan:
            value = plan[name]
            lines.append(f"- {text}: {' or '.join(value) if isinstance(value, list) else value}")
    if plan.get("start_from") or plan.get("start_to"):
        lines.append(f"- study start date: from {plan.get('start_from', 'any date')} to {plan.get('start_to', 'any date')}, both days included")
    return "\n".join(lines)


def writer_prompt(row: dict) -> str:
    style = f"Write as {STYLES[row['style']]}."
    if row["free_opening"]:
        style += ' Do not start with "How many".'
    if row["plan"]["operation"] == "count":
        return f"""Write one question that a person would ask a search tool for the ClinicalTrials.gov registry.
The question asks for the number of studies that meet all of these filters:
{filters_in_words(row['plan'])}

{style}
Rules:
- State every filter, and add no other filter. For example, do not say "completed", "recruiting", "interventional" or "drug trials" unless a filter says so.
- Keep each filter's exact meaning. If two phases are given, a study in either phase counts. A country is a study site, not the sponsor's home.
- Say dates as a person would ("since 2019", "before 2020", "in 2015", "between 2018 and 2021"), with explicit years, and say that they are start dates.
- Keep the names of drugs, sponsors and countries. You may use an everyday name or a common abbreviation for the disease if it means exactly the same disease.
Reply with the question only."""
    topic = f"The question is about {row['topic']}."
    if row["plan"]["refusal"] == "out_of_scope":
        about = "The question must not be about clinical trials, studies or treatment advice for a person. " + topic
    elif row["plan"]["refusal"] == "medical_advice":
        about = f"The question asks for medical advice about a specific person. {topic} The disease is {row['disease']}."
    else:
        about = (f"The question is about clinical trials for {row['disease']}, and it cannot be answered by filtering studies on condition, "
                 f"intervention, lead sponsor, country, recruitment status, phase, study type and start date. {topic} It does not ask for medical advice.")
    return f"""Write one question that a person might type into a search tool for the ClinicalTrials.gov registry, although the tool cannot answer it.
{about}

{style}
Reply with the question only."""


def ask_writer(jobs: list[tuple[dict, str, int]]) -> None:
    def one(job):
        row, prompt, version = job
        text = " ".join(api_call(prompt).strip().strip('"').split())
        with DRAFTS.open("a") as f:
            f.write(json.dumps({"id": row["id"], "version": version, "question": text}, ensure_ascii=False) + "\n")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, jobs))


def current_rows() -> list[dict]:
    """The 300 rows, with a plan swapped for a spare one where the review says so."""
    rows = load(PLANS)
    spares = {r["id"]: r for r in rows if r["id"].startswith("spare")}
    swaps = {r["id"]: r["new_plan"] for r in load(REVIEW) if r.get("new_plan")}
    out = []
    for row in rows:
        if row["id"] in swaps:
            row = {**row, **{k: v for k, v in spares[swaps[row["id"]]].items() if k != "id"}}
        if row["id"] not in spares:
            out.append(row)
    return out


def write() -> None:
    done = {d["id"] for d in load(DRAFTS)}
    ask_writer([(row, writer_prompt(row), 1) for row in current_rows() if row["id"] not in done])


def rewrite() -> None:
    """Each review line is {id, version, problem}: the version that was read and what is wrong with it."""
    rows, drafts = {r["id"]: r for r in current_rows()}, {(d["id"], d["version"]): d["question"] for d in load(DRAFTS)}
    jobs = []
    for note in load(REVIEW):
        key = (note["id"], note["version"])
        if (note["id"], note["version"] + 1) in drafts:
            continue
        prompt = writer_prompt(rows[note["id"]])
        if not note.get("new_plan"):
            prompt += f"\n\nYour earlier question was: {drafts[key]}\nA reviewer found this problem: {note['problem']}\nWrite the question again without it."
        jobs.append((rows[note["id"]], prompt, note["version"] + 1))
    ask_writer(jobs)


def freeze() -> None:
    last = {d["id"]: d for d in sorted(load(DRAFTS), key=lambda d: d["version"])}
    save(QUESTIONS, [{"id": r["id"], "tag": r["plan"].get("refusal", "count"), "style": r["style"], "question": last[r["id"]]["question"],
                      "plan": r["plan"]} for r in current_rows()])


if __name__ == "__main__":
    {"sample": sample, "write": write, "rewrite": rewrite, "freeze": freeze}[sys.argv[1]]()
