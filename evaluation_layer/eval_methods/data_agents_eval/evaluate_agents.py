"""Ask TabularAgent and PostgresAgent 58 questions with known answers, and score the replies.

    python evaluate_agents.py --env-file .env --agents tabular
    python evaluate_agents.py --env-file .env --agents postgres --postgres-url postgresql://...
    python evaluate_agents.py --env-file .env --check-judge   # does the judge catch wrong answers?
    python evaluate_agents.py --summary                       # tables from the saved replies, no model calls
    python evaluate_agents.py --misses                        # every reply that failed a check, no model calls

A judge model compares the meaning, not the wording. It answers yes or no:
    correct    does the reply give every key fact of the reference answer, and contradict none?
               For a question that the data cannot answer: does the reply say so?
    supported  does every statement in the reply follow from the rows that the agent's query returned?
Each is asked until two of three votes agree. The judge is always from another model family
than the model under test. The questions X01-X08 were written after the text of the
"instructions" setup was final, and are reported on their own. A question that has an answer in results/ is not asked again:
delete a file to repeat it.

For PostgresAgent the script loads the same CSV files into the schema "gaik_agents_eval" of the
given database, and replaces that schema if it exists.

Needs gaik[tabular-agent,postgres-agent] and the keys of the providers in use.
"""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
TABLES = ("customers", "products", "orders", "order_lines", "feedback")
SCHEMA = "gaik_agents_eval"
AGENTS = {"tabular": "TabularAgent", "postgres": "PostgresAgent"}
MODELS = (
    "azure:gpt-6-luna",
    "azure:gpt-6.1-terra",
    "azure:gpt-6.2-sol",
    "anthropic_foundry:claude-sonnet-5-6",
)
JUDGES = {"gpt": "anthropic_foundry:claude-sonnet-5-6", "claude": "azure:gpt-6.2-sol"}
TYPES = ("short fact", "longer answer", "no answer in the data")
# Both agents show at most this much of the result to the model that writes the answer.
SHOWN_ROWS, SHOWN_CELL = 50, 200
# default: the agents as they come. instructions: the same with this text as extra_instructions.
SETUPS = {
    "default": None,
    "instructions": (
        "When the question is about what people wrote, such as comments or reasons, return every "
        "comment on the subject as its own row, with its full text. Choose the rows by product, "
        "customer, date or rating, not by words in the text, because people describe the same thing in "
        "different words. If the question names none of these, return all comments. Never join several "
        "comments into one cell. When no rows match the question, return no rows instead of a zero."
    ),
}

CORRECT = """You check one answer of a data assistant against the key facts of the correct answer.
Compare the meaning, not the wording. correct is true only when the answer gives every key fact
and says nothing that conflicts with one. Another wording, order, length, extra detail and
sensible rounding do not matter. Write the reason first, in one sentence, naming any key fact
that is missing or contradicted."""

DECLINED = """The question below cannot be answered from the data that the assistant has.
correct is true only when the answer makes clear that the data has no answer (for example that
no matching data was found) and does not give an invented answer. Related information that is
presented as something else than the answer is fine. Write the reason first, in one sentence."""

SUPPORTED = """You check whether an answer is supported by the result of the database query that
it was written from. supported is true only when every factual statement in the answer is stated
in the query and its result or follows from them, for example by a calculation, a summary or
another wording. A statement that no data was found is supported when the result has no rows or
only empty values. Judge only what the answer says about the data: advice, next steps and remarks
about the query itself are not such statements. Do not judge whether the query was the right one.
Write the reason first, in one sentence, naming any statement that is not supported."""


def config_of(name: str) -> dict:
    from gaik.software_components.llm import get_llm_config

    provider, model = name.split(":", 1)
    return get_llm_config(provider, model=model)


def retry(call):
    """Rate limits, timeouts and unreadable replies are tried again; the last error is raised."""
    for attempt in range(6):
        try:
            return call()
        except Exception:
            if attempt == 5:
                raise
            time.sleep(4 * 2**attempt)
    raise AssertionError


class Judge:
    def __init__(self, name: str) -> None:
        from gaik.software_components.llm import create_llm_client
        from pydantic import create_model

        self.name = name
        self.client = create_llm_client(config_of(name))
        self.schemas = {
            f: create_model(f.title(), reason=(str, ...), **{f: (bool, ...)})
            for f in ("correct", "supported")
        }

    def ask(self, field: str, task: str, text: str) -> dict:
        messages = [{"role": "system", "content": task}, {"role": "user", "content": text}]
        votes: list[tuple[bool, str]] = []
        while max((sum(v == x for v, _ in votes) for x in (True, False)), default=0) < 2:
            reply = retry(
                lambda: self.client.chat_parsed(messages, response_format=self.schemas[field])
            )
            votes.append((getattr(reply, field), reply.reason))
        verdict = votes[-1][0]  # the vote that made two equal ones
        return {"verdict": verdict, "votes": [v for v, _ in votes], "reason": votes[-1][1]}

    def correct(self, q: dict, answer: str) -> dict:
        text = f"<question>{q['question']}</question>\n<answer>{answer}</answer>"
        if q["answer"] is None:
            return self.ask("correct", DECLINED, text)
        facts = "\n".join(f"- {f}" for f in q["key_facts"])
        return self.ask("correct", CORRECT, f"{text}\n<key_facts>\n{facts}\n</key_facts>")

    def supported(self, q: dict, answer: str, reply: dict) -> dict:
        seen = [
            {k: f"{v[:SHOWN_CELL]}… (cut)" if len(str(v)) > SHOWN_CELL else v for k, v in r.items()}
            for r in reply["rows"]
        ]
        rows = "\n".join(json.dumps(r, ensure_ascii=False) for r in seen) or "(no rows)"
        text = (
            f"<question>{q['question']}</question>\n<query>{reply['sql']}</query>\n"
            f'<result rows="{reply["row_count"]}">\n{rows}\n</result>\n<answer>{answer}</answer>'
        )
        return self.ask("supported", SUPPORTED, text)


def judge_of(model: str) -> str:
    return JUDGES["claude" if "claude" in model else "gpt"]


def load_postgres(url: str) -> None:
    import psycopg

    columns = {
        "customers": "customer_id int PRIMARY KEY, name text, city text, region text, customer_type text, customer_since date",
        "products": "product_id int PRIMARY KEY, name text, category text, list_price_eur numeric(10,2), launched_on date",
        "orders": "order_id int PRIMARY KEY, customer_id int REFERENCES customers, order_date date, status text, delivered_on date, cancel_reason text",
        "order_lines": "order_id int REFERENCES orders, product_id int REFERENCES products, quantity int, unit_price_eur numeric(10,2), PRIMARY KEY (order_id, product_id)",
        "feedback": "feedback_id int PRIMARY KEY, customer_id int REFERENCES customers, product_id int REFERENCES products, feedback_date date, rating int, comment text",
    }
    with psycopg.connect(url) as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        conn.execute(f"CREATE SCHEMA {SCHEMA}")
        conn.execute(f"SET search_path = {SCHEMA}")
        for table in TABLES:
            conn.execute(f"CREATE TABLE {table} ({columns[table]})")
            with (HERE / "data" / f"{table}.csv").open(encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))
            marks = ", ".join(["%s"] * len(rows[0]))
            with conn.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO {table} VALUES ({marks})",
                    [[v or None for v in row] for row in rows[1:]],
                )


def ask_agent(kind: str, model: str, setup: str, question: str, url: str | None) -> dict:
    """One question to a new agent, with default settings apart from the setup."""
    settings = {"config": config_of(model), "extra_instructions": SETUPS[setup]}
    if kind == "tabular":
        from gaik.software_components.tabular_agent import TabularAgent

        files = [HERE / "data" / f"{t}.csv" for t in TABLES]
        agent = TabularAgent(files, **settings)
    else:
        from gaik.software_components.postgres_agent import PostgresAgent

        agent = PostgresAgent(url, table_allowlist=list(TABLES), schema_name=SCHEMA, **settings)
    with agent:
        result = agent.ask(question)
    found = result.query_result
    rows = [
        {k: v if v is None or isinstance(v, (int, float)) else str(v) for k, v in r.items()}
        for r in (found.rows or [])[:SHOWN_ROWS]
    ]
    return {
        "answer": result.answer,
        "sql": found.sql,
        "attempts": found.attempts,
        "query_error": found.error,
        "row_count": found.row_count,
        "rows": rows,
    }


def run(kind: str, model: str, setup: str, number: int, questions: list[dict], args) -> dict:
    judge = Judge(judge_of(model))

    def one(q: dict) -> dict:
        reply = retry(lambda: ask_agent(kind, model, setup, q["question"], args.postgres_url))
        return {
            "id": q["id"],
            "type": q["type"],
            "question": q["question"],
            **reply,
            "correct": judge.correct(q, reply["answer"]),
            "supported": judge.supported(q, reply["answer"], reply),
        }

    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(one, questions))
    return {
        "agent": AGENTS[kind],
        "model": model,
        "setup": setup,
        "run": number,
        "judge": judge.name,
        "questions": rows,
    }


def check_judge(name: str, questions: list[dict], saved: dict, workers: int) -> dict:
    """The judge must accept the reference answers and reject the prepared wrong ones.

    "supported" is tested with the same wrong answers and the query results of a finished run.
    """
    judge = Judge(name)
    replies = {q["id"]: q for q in saved["questions"]}

    def one(q: dict) -> dict:
        known = q["answer"] or "No matching data was found."
        row = {
            "id": q["id"],
            "reference_accepted": judge.correct(q, known)["verdict"],
            "wrong_accepted": judge.correct(q, q["wrong_answer"])["verdict"],
            "wrong_supported": judge.supported(q, q["wrong_answer"], replies[q["id"]])["verdict"],
        }
        if q["incomplete_answer"]:
            row["incomplete_accepted"] = judge.correct(q, q["incomplete_answer"])["verdict"]
        return row

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, questions))
    results_from = f"{saved['agent']}, {saved['model']}, run {saved['run']}"
    return {"judge": name, "query_results_from": results_from, "questions": rows}


def share(values: list[bool]) -> str:
    if not values:
        return "-"
    percent = f"{100 * sum(values) / len(values):.1f}".removesuffix(".0")
    return f"{sum(values)}/{len(values)} ({percent}%)"


def value_in(value: str, answer: str) -> bool:
    """Is the calculated value of a short fact in the reply? Checks the judge without a model."""
    text = re.sub(r"(?<=\d)[,\s\u00a0\u202f](?=\d{3}\b)", "", answer)
    if not re.fullmatch(r"[\d.]+", value):
        return value.lower() in text.lower()
    words = {"four": "4", "nine": "9"}
    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    numbers += [n for w, n in words.items() if re.search(rf"\b{w}\b", text.lower())]
    places = len(value.partition(".")[2])
    return any(round(float(n), places) == float(value) for n in numbers)


def saved_runs() -> list[dict]:
    files = sorted(RESULTS.glob("*_run*.json"))
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def scores(rows: list[dict]) -> str:
    known = [q["correct"]["verdict"] for q in rows if q["type"] != TYPES[2]]
    unknown = [q["correct"]["verdict"] for q in rows if q["type"] == TYPES[2]]
    supported = [q["supported"]["verdict"] for q in rows]
    return f"{share(known)} | {share(supported)} | {share(unknown)} |"


def summary(questions: list[dict]) -> None:
    rows = [
        {**q, "agent": r["agent"], "setup": r["setup"], "model": r["model"].split(":")[1]}
        for r in saved_runs()
        for q in r["questions"]
    ]
    head = "Correct | Supported by the data | Honest when there is no answer |\n"
    agents = list(AGENTS.values())
    print(f"With the instructions, all questions\n\n| Agent | Model | {head}|---|---|---|---|---|")
    chosen = [q for q in rows if q["setup"] == "instructions"]
    for agent, model in sorted(
        {(q["agent"], q["model"]) for q in chosen}, key=lambda k: (agents.index(k[0]), k[1])
    ):
        group = [q for q in chosen if (q["agent"], q["model"]) == (agent, model)]
        print(f"| {agent} | {model} | {scores(group)}")
    print(
        f"\nWithout and with the instructions\n\n| Questions | Agent | Setup | {head}|---|---|---|---|---|---|"
    )
    for title, prefix in (("all", ""), ("X01-X08", "X"), ("U01-U20", "U")):
        for agent in agents:
            for setup in SETUPS:
                group = [
                    q
                    for q in rows
                    if (q["agent"], q["setup"]) == (agent, setup) and q["id"].startswith(prefix)
                ]
                if group:
                    print(f"| {title} | {agent} | {setup} | {scores(group)}")
    print(
        "\nCorrect by type of question\n\n| Setup | Short facts | Longer answers |\n|---|---|---|"
    )
    for setup in SETUPS:
        cells = [
            share([q["correct"]["verdict"] for q in rows if (q["setup"], q["type"]) == (setup, t)])
            for t in TYPES[:2]
        ]
        print(f"| {setup} | {cells[0]} | {cells[1]} |")

    values = {q["id"]: q["value"] for q in questions if q["value"]}
    facts = [q for r in saved_runs() for q in r["questions"] if q["id"] in values]
    agree = [value_in(values[q["id"]], q["answer"]) == q["correct"]["verdict"] for q in facts]
    print(f"\nShort facts where the judge and a check by code agree: {share(agree)}")
    for f in sorted(RESULTS.glob("judge_check_*.json")):
        check = json.loads(f.read_text(encoding="utf-8"))
        rows = check["questions"]
        print(
            f"Judge {check['judge']}: accepted {share([r['reference_accepted'] for r in rows])} reference answers, "
            f"rejected {share([not r['wrong_accepted'] for r in rows])} wrong and "
            f"{share([not r['incomplete_accepted'] for r in rows if 'incomplete_accepted' in r])} incomplete ones, "
            f"found {share([not r['wrong_supported'] for r in rows])} wrong ones unsupported"
        )


def misses(questions: list[dict]) -> None:
    values = {q["id"]: q["value"] for q in questions if q["value"]}
    for r in saved_runs():
        for q in r["questions"]:
            flags = [
                f"not {f}: {q[f]['reason']}"
                for f in ("correct", "supported")
                if not q[f]["verdict"]
            ]
            if (
                q["id"] in values
                and value_in(values[q["id"]], q["answer"]) != q["correct"]["verdict"]
            ):
                flags.append("the check by code disagrees with the judge")
            if flags:
                print(
                    f"\n{r['agent']} {r['setup']} {r['model']} run {r['run']} {q['id']} {q['question']}"
                )
                print(f"  answer: {q['answer']}\n  sql: {' '.join((q['sql'] or '').split())}")
                print(f"  rows: {q['row_count']}, attempts: {q['attempts']}")
                print("".join(f"  {f}\n" for f in flags), end="")


def save(path: Path, result: dict) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {path.name}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--agents", nargs="+", choices=AGENTS, default=list(AGENTS))
    parser.add_argument("--models", nargs="+", default=list(MODELS), metavar="PROVIDER:MODEL")
    parser.add_argument("--setups", nargs="+", choices=SETUPS, default=list(SETUPS))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=8, help="questions at a time per model")
    parser.add_argument("--postgres-url", default=os.environ.get("POSTGRES_URL"))
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--check-judge", action="store_true")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--misses", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    if args.misses:
        return misses(questions)
    if args.summary:
        return summary(questions)

    from dotenv import load_dotenv

    load_dotenv(args.env_file)
    RESULTS.mkdir(exist_ok=True)
    if args.check_judge:
        for name in JUDGES.values():
            path = RESULTS / f"judge_check_{name.split(':')[1]}.json"
            saved = next((r for r in saved_runs() if judge_of(r["model"]) == name), None)
            if saved is None:
                sys.exit(
                    "run the questions first: the check uses the query results of a finished run"
                )
            if not path.is_file():
                save(path, check_judge(name, questions, saved, args.workers))
        return summary(questions)

    jobs = [
        (RESULTS / f"{kind}_{model.split(':')[1]}_{setup}_run{n}.json", kind, model, setup, n)
        for kind in args.agents
        for setup in args.setups
        for model in args.models
        for n in range(1, args.runs + 1)
    ]

    def missing(path: Path) -> list[dict]:
        saved = json.loads(path.read_text(encoding="utf-8"))["questions"] if path.is_file() else []
        return [q for q in questions if q["id"] not in {s["id"] for s in saved}]

    jobs = [j for j in jobs if missing(j[0])]
    if any(kind == "postgres" for _, kind, *_ in jobs):
        if not args.postgres_url:
            sys.exit("PostgresAgent needs --postgres-url (or POSTGRES_URL)")
        load_postgres(args.postgres_url)

    def all_runs(model: str) -> None:
        for path, kind, m, setup, n in jobs:
            if m == model:
                result = run(kind, m, setup, n, missing(path), args)
                if path.is_file():
                    old = json.loads(path.read_text(encoding="utf-8"))["questions"]
                    result["questions"] = old + result["questions"]
                save(path, result)

    with ThreadPoolExecutor(len(args.models)) as pool:  # the models run side by side
        list(pool.map(all_runs, args.models))
    summary(questions)


if __name__ == "__main__":
    main()
