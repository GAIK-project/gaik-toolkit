"""Classify the 100 test documents with DocumentClassifier and compare with the correct types.

    python evaluate_classifier.py --env-file .env     # 4 models, 3 runs each
    python evaluate_classifier.py --summary           # tables from the saved results, no model calls
    python evaluate_classifier.py --misses            # every wrong answer, no model calls

With --vision, only the 47 PDFs are classified, with the option parser="vision": a model reads the
whole first page as a picture, instead of the first 1,000 characters of its text.

The classifier is used as it comes: it gets the eight type names and the file, nothing else. It
answers with one of the names or with "unknown". Plain code compares the answer with answers.json.

A model call that fails makes the classifier answer "unknown". That is not an answer about the
document, so the script asks again, up to six times, and saves how many calls failed. A document
that has an answer in results/ is not asked again: delete a file to repeat it.

Needs gaik[classifier] and the keys of the providers in use.
"""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
MODELS = (
    "azure:gpt-6-luna",
    "azure:gpt-6.1-terra",
    "azure:gpt-6.2-sol",
    "anthropic_foundry:claude-sonnet-5-6",
)
RUNS = 3
ATTEMPTS = 6
TYPES = [
    name
    for name in json.loads((HERE / "types.json").read_text(encoding="utf-8"))
    if name != "unknown"
]
ANSWERS = json.loads((HERE / "answers.json").read_text(encoding="utf-8"))
FAILED = ("Classification error", "No text content")


def classify(classifier, file: str, parser: str | None) -> dict:
    path = HERE / "documents" / file
    for attempt in range(ATTEMPTS):
        try:
            result = classifier.classify(str(path), TYPES, parser=parser)[file]
            if not result["reasoning"].startswith(FAILED):
                return {"file": file, **result, "failed_calls": attempt}
            error = result["reasoning"]
        except Exception as e:  # a scan that could not be read
            error = str(e)
        if attempt < ATTEMPTS - 1:
            time.sleep(4 * 2**attempt)
    return {"file": file, "class": None, "error": error[:200], "failed_calls": ATTEMPTS}


def run_model(model: str, workers: int, vision: bool) -> None:
    from gaik.software_components.doc_classifier import DocumentClassifier
    from gaik.software_components.llm import get_llm_config

    provider, name = model.split(":", 1)
    classifier = DocumentClassifier(get_llm_config(provider, model=name))
    parser = "vision" if vision else None
    files = [a["file"] for a in ANSWERS if not vision or a["format"] == "pdf"]
    for run in range(1, RUNS + 1):
        path = result_path(model, run, vision)
        done = {r["file"]: r for r in load(path) if r["class"]}
        missing = [file for file in files if file not in done]
        with ThreadPoolExecutor(workers) as pool:
            for result in pool.map(lambda file: classify(classifier, file, parser), missing):
                done[result["file"]] = result
        path.write_text(json.dumps([done[file] for file in files], indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8", newline="\n")  # fmt: skip
        print(f"{model} run {run}: {len(missing)} asked", flush=True)


def result_path(model: str, run: int, vision: bool) -> Path:
    return RESULTS / f"{model.split(':')[1]}-{'vision-' * vision}run{run}.json"


def load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def rows(vision: bool) -> list[dict]:
    """One row for each saved answer: the correct type and what the classifier said."""
    truth = {a["file"]: a for a in ANSWERS}
    return [{**truth[r["file"]], "said": r["class"], "model": m, "run": n, "failed": r["failed_calls"],
             "confidence": r.get("confidence"), "reasoning": r.get("reasoning")}
            for m in MODELS for n in range(1, RUNS + 1) for r in load(result_path(m, n, vision))]  # fmt: skip


def share(part: int, whole: int) -> str:
    """A percentage with one decimal that never shows 100% when something was wrong."""
    if not whole:
        return "-"
    value = round(100 * part / whole, 1)
    return f"{min(value, 99.9) if part < whole else value:g}%"


def right(some: list[dict]) -> str:
    return f"{share(sum(r['said'] == r['type'] for r in some), len(some))} ({sum(r['said'] == r['type'] for r in some)}/{len(some)})"


def scores(some: list[dict], name: str) -> tuple[float, float, float]:
    hit = sum(r["type"] == name == r["said"] for r in some)
    precision = hit / max(1, sum(r["said"] == name for r in some))
    recall = hit / max(1, sum(r["type"] == name for r in some))
    return precision, recall, 2 * precision * recall / max(1e-9, precision + recall)


def summary(vision: bool) -> None:
    data = rows(vision)
    print(
        '| Model | Accuracy | Mean F1 of the 8 types | Correctly "unknown" | Same answer in all runs | Failed calls | No answer |\n|---|---|---|---|---|---|---|'
    )
    for model in (*MODELS, None):
        some = [r for r in data if model in (None, r["model"])]
        if not some:
            continue
        said: dict = {}
        for r in some:
            said.setdefault((r["model"], r["file"]), set()).add(r["said"])
        f1 = sum(scores(some, t)[2] for t in TYPES) / len(TYPES)
        print(f"| {model or 'All'} | {right(some)} | {f1:.3f} | {right([r for r in some if r['type'] == 'unknown'])} "
              f"| {share(sum(len(s) == 1 for s in said.values()), len(said))} | {sum(r['failed'] for r in some)} | {sum(r['said'] is None for r in some)} |")  # fmt: skip
    print("\n| Type | Precision | Recall | F1 |\n|---|---|---|---|")
    for name in (*TYPES, "unknown"):
        print(f"| {name} | " + " | ".join(f"{x:.3f}" for x in scores(data, name)) + " |")
    for key in ("difficulty", "format", "language"):
        print(
            f"\n| {key} | Documents | Accuracy |"
            + "".join(f" {m.split(':')[1]} |" for m in MODELS)
            + "\n"
            + "|---" * 7
            + "|"
        )
        for value in sorted({r[key] for r in data}):
            some = [r for r in data if r[key] == value]
            print(
                f"| {value} | {len({r['file'] for r in some})} | {right(some)} | "
                + " | ".join(right([r for r in some if r["model"] == m]) for m in MODELS)
                + " |"
            )
    print("\nMix-ups (correct type -> answer):")
    for (a, b), n in Counter(
        (r["type"], r["said"]) for r in data if r["type"] != r["said"]
    ).most_common():
        print(f"  {n:4d}  {a} -> {b}")


def misses(vision: bool) -> None:
    for r in sorted(rows(vision), key=lambda r: (r["file"], r["model"], r["run"])):
        if r["said"] != r["type"]:
            print(
                f"{r['file']} [{r['difficulty']}, {r['language']}] {r['type']} -> {r['said']} ({r['confidence']}) {r['model']} run {r['run']}: {r['reasoning']}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--env-file")
    parser.add_argument("--workers", type=int, default=6, help="documents at a time for each model")
    parser.add_argument("--vision", action="store_true", help="the PDFs only, with parser='vision'")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--misses", action="store_true")
    args = parser.parse_args()
    if args.summary or args.misses:
        return (misses if args.misses else summary)(args.vision)

    from dotenv import load_dotenv

    load_dotenv(args.env_file)
    logging.disable(logging.CRITICAL)
    for answer in ANSWERS:
        if (
            hashlib.sha256((HERE / "documents" / answer["file"]).read_bytes()).hexdigest()
            != answer["sha256"]
        ):
            raise SystemExit(
                f"{answer['file']} is not the document that answers.json was written for"
            )
    RESULTS.mkdir(exist_ok=True)
    with ThreadPoolExecutor(len(MODELS)) as pool:
        for job in [pool.submit(run_model, model, args.workers, args.vision) for model in MODELS]:
            job.result()
    summary(args.vision)


if __name__ == "__main__":
    main()
