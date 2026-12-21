"""Translate the Finnish transcripts of every set in data/ (source_fi/) with one or more models.

Usage:
    python src/translate.py GPT-6.2-Sol=gpt-6.2-sol Claude-Opus-5.5=claude-opus-5-5

Each argument is FOLDER_NAME=model_or_deployment_name. Existing files are kept.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_sets import data_sets
from llm_clients import call

BASE = Path(__file__).resolve().parent.parent


def main(models: list[str]) -> None:
    system = (BASE / "prompts/translate.system.txt").read_text(encoding="utf-8").strip()
    user = (BASE / "prompts/translate.user.txt").read_text(encoding="utf-8").strip()

    def run(job: tuple[str, str, Path, Path]) -> None:
        folder, model, source, results = job
        target = results / folder / source.name
        if target.exists():
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8").strip()
        target.write_text(call(model, system, user.replace("{source}", text)), encoding="utf-8")
        print(f"{results.parent.name}/{folder}: {source.name}", flush=True)

    jobs = [
        (*spec.split("=", 1), source, folder / "translation_results")
        for folder in data_sets().values()
        for spec in models
        for source in sorted((folder / "source_fi").glob("*.txt"))
    ]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(run, jobs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", help="FOLDER_NAME=model_name")
    main(parser.parse_args().models)
