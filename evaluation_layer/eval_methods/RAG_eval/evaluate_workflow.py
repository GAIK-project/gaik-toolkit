"""Run GAIK's RAGWorkflow on questions with known answers, and score passages and answers.

    python evaluate_workflow.py                     # all search settings
    python evaluate_workflow.py --settings semantic --runs 3
    python evaluate_workflow.py --check-judge       # does the judge catch wrong answers?
    python evaluate_workflow.py --summary           # tables from the saved results, no model calls

Passages are checked by code: a passage counts when it contains the evidence quote saved
with the question. Answers are checked by a judge model that answers yes/no questions; each
is asked three times and the majority counts. Finished runs in results/ are not run again:
delete a file to repeat it.

Needs gaik[rag-workflow-text], the keys of the answer and judge providers in the environment
or a .env file (--env-file), and sentence-transformers for the "rerank" setting.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SETTINGS = {
    "semantic": {},
    "hybrid": {"retriever_hybrid": True},
    "rerank": {"retriever_rerank": True},  # gaik's default reranker, trained on English
    "rerank-multilingual": {
        "retriever_rerank": True,
        "retriever_rerank_model": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
    },
}
VOTES = 3

CORRECT = """You check one answer of a document assistant against the known answer.
correct is true only when the answer gives every fact in the known answer that the question
asks for, and says nothing that conflicts with the known answer. Extra true detail, another
wording, another language, citations and more or less length do not matter.
Write the reason first, in one sentence."""

DECLINED = """The question below cannot be answered from the company's documents.
correct is true only when the answer says that the information is not in the documents (or
was not found) and does not give an invented answer. Related information that is presented
as something else than the answer is fine. Write the reason first, in one sentence."""

SUPPORTED = """You check whether an answer is supported by the passages it was written from.
supported is true only when every factual statement in the answer is stated in the passages
or follows directly from them, for example by a calculation. A statement that something was
not found in the documents counts as supported when the passages do not contain it.
Write the reason first, in one sentence, naming any statement that is not supported."""


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u2019", "'")).strip().lower()


def parts_found(evidence: list[list[str]], passages: list[str]) -> int:
    """How many evidence parts the passages contain together."""
    texts = [plain(p) for p in passages]
    return sum(any(plain(q) in t for q in part for t in texts) for part in evidence)


def score_passages(evidence: list[list[str]], passages: list[str]) -> dict:
    hits = [parts_found(evidence, [p]) > 0 for p in passages]
    return {
        "all_evidence_found": parts_found(evidence, passages) == len(evidence),
        "first_passage_relevant": bool(hits and hits[0]),
        "reciprocal_rank": 1 / (hits.index(True) + 1) if any(hits) else 0.0,
    }


class Judge:
    def __init__(self, provider: str, model: str) -> None:
        from gaik.software_components.llm import create_llm_client, get_llm_config
        from pydantic import create_model

        self.client = create_llm_client(get_llm_config(provider, model=model))
        self.schemas = {
            name: create_model(name.title(), reason=(str, ...), **{name: (bool, ...)})
            for name in ("correct", "supported")
        }

    def _once(self, field: str, task: str, text: str) -> tuple[bool, str]:
        messages = [{"role": "system", "content": task}, {"role": "user", "content": text}]
        for attempt in range(6):
            try:
                reply = self.client.chat_parsed(messages, response_format=self.schemas[field])
                return getattr(reply, field), reply.reason
            except Exception:  # rate limits and unreadable replies are tried again
                if attempt == 5:
                    raise
                time.sleep(4 * 2**attempt)
        raise AssertionError

    def ask(self, field: str, task: str, text: str) -> dict:
        with ThreadPoolExecutor(VOTES) as pool:
            votes = list(pool.map(lambda _: self._once(field, task, text), range(VOTES)))
        verdict = Counter(v for v, _ in votes).most_common(1)[0][0]
        reason = next(r for v, r in votes if v == verdict)
        return {"verdict": verdict, "votes": [v for v, _ in votes], "reason": reason}

    def correct(self, q: dict, answer: str) -> dict:
        text = f"<question>{q['question']}</question>\n<answer>{answer}</answer>"
        if q["answer"] is None:
            return self.ask("correct", DECLINED, text)
        return self.ask("correct", CORRECT, f"{text}\n<known_answer>{q['answer']}</known_answer>")

    def supported(self, q: dict, answer: str, passages: list[dict]) -> dict:
        blocks = "\n".join(
            f'<passage document="{p["document"]}" page="{p["page"]}">{p["text"]}</passage>'
            for p in passages
        )
        text = f"{blocks}\n<question>{q['question']}</question>\n<answer>{answer}</answer>"
        return self.ask("supported", SUPPORTED, text)


def run_setting(name: str, run: int, data: dict, judge: Judge, args: argparse.Namespace) -> dict:
    from gaik.software_components.llm import get_llm_config
    from gaik.software_modules.RAG_workflow import RAGWorkflow

    config = get_llm_config(args.provider, model=args.model)
    workflow = RAGWorkflow(
        api_config=config,
        parser="text",
        persist=False,
        collection_name=f"rag_eval_{name}_{run}",
        retriever_top_k=args.top_k,
        stream=False,
        conversation_history=False,
        **SETTINGS[name],
    )
    index = workflow.index_documents([REPO / d for d in data["documents"]])

    def one(q: dict) -> dict:
        for attempt in range(6):
            try:
                result = workflow.ask(q["question"])
                break
            except Exception:
                if attempt == 5:
                    raise
                time.sleep(4 * 2**attempt)
        passages = [
            {
                "document": d.metadata["document_name"],
                "page": d.metadata["page_number"],
                "text": d.page_content,
            }
            for d in result.documents
        ]
        row = {
            "id": q["id"],
            "type": q["type"],
            "question": q["question"],
            "answer": result.answer,
            "passages": passages,
            "correct": judge.correct(q, result.answer),
            "supported": judge.supported(q, result.answer, passages),
        }
        if q["evidence"]:
            row["retrieval"] = score_passages(q["evidence"], [p["text"] for p in passages])
            cited = [c.document.page_content for c in result.citations]
            row["cited_evidence"] = parts_found(q["evidence"], cited) == len(q["evidence"])
        return row

    # The first question loads the reranker once, before the threads share it.
    rows = [one(data["questions"][0])]
    with ThreadPoolExecutor(args.workers) as pool:
        rows += pool.map(one, data["questions"][1:])
    return {
        "setting": name,
        "run": run,
        "answer_model": config["model"],
        "embedding_model": config["embedding_model"],
        "judge": f"{args.judge_provider}/{args.judge_model}",
        "top_k": args.top_k,
        "indexed_passages": index.num_chunks,
        "questions": rows,
    }


def check_evidence(data: dict) -> None:
    """Every evidence quote must be found in the indexed text, or the test itself is wrong."""
    from gaik.software_modules.RAG_workflow.text_parser import TextRagParser

    texts = [
        plain(c.page_content)
        for d in data["documents"]
        for c in TextRagParser().convert_doc_to_chunks(REPO / d)
    ]
    for q in data["questions"]:
        for quote in (quote for part in q["evidence"] for quote in part):
            if not any(plain(quote) in t for t in texts):
                sys.exit(f"{q['id']}: evidence quote not found in any passage: {quote!r}")


def check_judge(data: dict, judge: Judge, folder: Path, workers: int) -> dict:
    """The judge must accept the known answers and reject the prepared wrong ones.

    The support question is tested with the same wrong answers and the passages that a
    finished run retrieved.
    """
    declined = "I could not find this in the provided documents."
    runs = sorted(folder.glob("*_run1.json"))
    if not runs:
        sys.exit("run the questions first: the check uses the passages of a finished run")
    saved = json.loads(runs[0].read_text(encoding="utf-8"))
    passages = {q["id"]: q["passages"] for q in saved["questions"]}

    def one(q: dict) -> dict:
        wrong = q["wrong_answer"]
        return {
            "id": q["id"],
            "known_accepted": judge.correct(q, q["answer"] or declined)["verdict"],
            "wrong_accepted": judge.correct(q, wrong)["verdict"],
            "wrong_supported": judge.supported(q, wrong, passages[q["id"]])["verdict"],
        }

    with ThreadPoolExecutor(workers) as pool:
        questions = list(pool.map(one, data["questions"]))
    return {"passages_from": runs[0].name, "questions": questions}


def summary(folder: Path) -> None:
    files = sorted(folder.glob("*_run*.json"))
    head = "| Setting | Run | All evidence found | ... in English | ... in Finnish "
    print(head + "| First passage right | MRR |\n|---|---|---|---|---|---|---|")
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    for r in runs:
        known = [q for q in r["questions"] if "retrieval" in q]
        s, n = [q["retrieval"] for q in known], len(known)
        found = {True: [], False: []}
        for q in known:
            found[q["type"] == "asked in Finnish"].append(q["retrieval"]["all_evidence_found"])
        print(
            f"| {r['setting']} | {r['run']} | {sum(x['all_evidence_found'] for x in s)}/{n} "
            f"| {sum(found[False])}/{len(found[False])} | {sum(found[True])}/{len(found[True])} "
            f"| {sum(x['first_passage_relevant'] for x in s)}/{n} "
            f"| {sum(x['reciprocal_rank'] for x in s) / n:.2f} |"
        )
    print("\n| Setting | Run | Correct answers | Correctly declined | Supported | Cited evidence |")
    print("|---|---|---|---|---|---|")
    for r in runs:
        known = [q for q in r["questions"] if "retrieval" in q]
        other = [q for q in r["questions"] if "retrieval" not in q]
        print(
            f"| {r['setting']} | {r['run']} "
            f"| {sum(q['correct']['verdict'] for q in known)}/{len(known)} "
            f"| {sum(q['correct']['verdict'] for q in other)}/{len(other)} "
            f"| {sum(q['supported']['verdict'] for q in r['questions'])}/{len(r['questions'])} "
            f"| {sum(q['cited_evidence'] for q in known)}/{len(known)} |"
        )
    for r in runs:
        for q in r["questions"]:
            found = q.get("retrieval", {}).get("all_evidence_found", True)
            flags = [
                label
                for label, ok in (
                    ("evidence not found", found),
                    ("answer not correct", q["correct"]["verdict"]),
                    ("answer not supported", q["supported"]["verdict"]),
                    ("evidence not cited", q.get("cited_evidence", True)),
                )
                if not ok
            ]
            if flags:
                print(f"{r['setting']} run {r['run']} {q['id']}: {', '.join(flags)}")
    check = folder / "judge_check.json"
    if check.is_file():
        rows = json.loads(check.read_text(encoding="utf-8"))["questions"]
        print(
            f"\nJudge check: {sum(r['known_accepted'] for r in rows)}/{len(rows)} known answers "
            f"accepted, {sum(not r['wrong_accepted'] for r in rows)}/{len(rows)} wrong ones "
            f"rejected, {sum(not r['wrong_supported'] for r in rows)}/{len(rows)} wrong ones "
            "found unsupported"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--questions", type=Path, default=HERE / "data/halden/questions.json")
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--settings", nargs="+", choices=SETTINGS, default=list(SETTINGS))
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--provider", default="azure")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--judge-provider", default="anthropic_foundry")
    parser.add_argument("--judge-model", default="claude-sonnet-5-6")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--check-judge", action="store_true")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if not args.summary:
        from dotenv import load_dotenv

        load_dotenv(args.env_file)
        args.results.mkdir(parents=True, exist_ok=True)
        data = json.loads(args.questions.read_text(encoding="utf-8"))
        check_evidence(data)
        judge = Judge(args.judge_provider, args.judge_model)
        jobs = [(f"{s}_run{r}", s, r) for s in args.settings for r in range(1, args.runs + 1)]
        if args.check_judge:
            jobs = [("judge_check", "", 0)]
        for stem, setting, run in jobs:
            path = args.results / f"{stem}.json"
            if path.is_file():
                continue
            if args.check_judge:
                result = check_judge(data, judge, args.results, args.workers)
            else:
                result = run_setting(setting, run, data, judge, args)
            path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"wrote {path.name}")
    summary(args.results)


if __name__ == "__main__":
    main()
