"""Blind MQM judging of every translation and of the reference.

Every set in data/ is judged. Each judge sees the Finnish source and one English text,
never the model name or the reference as a reference. A judge does not score a model
from its own provider.

Usage:
    python src/mqm_judge.py

Appends one line per judgement to results/judgements.jsonl. Judgements already in
the file are skipped, so delete it (or use --output) to judge again.
"""

from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from data_sets import data_sets
from llm_clients import call, provider_of

BASE = Path(__file__).resolve().parent.parent
JUDGES = ("gpt-6.2-astra", "claude-opus-5-5", "gemini-4-argon")
REFERENCE = "REFERENCE"


def _family(folder: str) -> str | None:
    """Provider of the model that wrote a folder, or None when the name does not tell."""
    try:
        return provider_of(folder)
    except ValueError:
        return None


def _normalise(text: str) -> str:
    for quote, plain in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(quote, plain)
    return re.sub(r"\s+", " ", text)


def main(output: Path) -> None:
    system = (BASE / "prompts/mqm-v1.system.txt").read_text(encoding="utf-8")
    user = (BASE / "prompts/mqm-v1.user.txt").read_text(encoding="utf-8")
    schema = json.loads((BASE / "prompts/mqm-v1.schema.json").read_text(encoding="utf-8"))

    done = set()
    if output.exists():
        for line in output.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["set"], row["model"], row["judge"], row["clip"]))

    jobs = []
    for label, data in data_sets().items():
        candidates = {
            d.name: d for d in sorted((data / "translation_results").iterdir()) if d.is_dir()
        }
        candidates[REFERENCE] = data / "ground_truth"
        for model, folder in candidates.items():
            for judge in JUDGES:
                for source in sorted((data / "source_fi").glob("*.txt")):
                    if (
                        _family(model) != provider_of(judge)
                        and (
                            label,
                            model,
                            judge,
                            source.stem,
                        )
                        not in done
                    ):
                        jobs.append((label, model, folder, judge, source))

    def run(job: tuple[str, str, Path, str, Path]) -> dict:
        label, model, folder, judge, source = job
        finnish = source.read_text(encoding="utf-8").strip()
        candidate = (folder / source.name).read_text(encoding="utf-8").strip()
        message = user.replace("{source}", finnish).replace("{candidate}", candidate)
        answer = json.loads(call(judge, system, message, schema))
        missing = sum(
            _normalise(error["target_span"]) not in _normalise(candidate)
            for error in answer["errors"]
        )
        return {
            "set": label,
            "model": model,
            "judge": judge,
            "clip": source.stem,
            "source_words": len(finnish.split()),
            "spans_not_found": missing,
            **answer,
        }

    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"{len(jobs)} judgements to run")
    with ThreadPoolExecutor(12) as pool, output.open("a", encoding="utf-8") as handle:
        for future in as_completed([pool.submit(run, job) for job in jobs]):
            handle.write(json.dumps(future.result(), ensure_ascii=False) + "\n")
            handle.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=BASE / "results/judgements.jsonl")
    main(parser.parse_args().output)
