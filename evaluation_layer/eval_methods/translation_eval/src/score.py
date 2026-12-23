"""Score the translations: MQM error points and reference-based metrics.

Every set in data/ is scored on its own; sets are never pooled. MQM figures come from
results/judgements.jsonl (see mqm_judge.py). BLEU, chrF and TER are computed with
sacrebleu on the unchanged texts against each set's ground_truth/. No API calls are
made. TER on long documents takes a few minutes.

Usage:
    python src/score.py
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import sacrebleu
from data_sets import data_sets

BASE = Path(__file__).resolve().parent.parent
WEIGHTS = {"critical": 10, "major": 5, "minor": 1}
REFERENCE = "REFERENCE"


def mqm_table(rows: list[dict]) -> None:
    cells = {(row["model"], row["judge"], row["clip"]): row for row in rows}
    models = sorted({row["model"] for row in rows})
    judges = sorted({row["judge"] for row in rows})
    clips = sorted({row["clip"] for row in rows})

    def per_clip(row: dict) -> tuple[float, float, float]:
        errors, words = row["errors"], row["source_words"]
        points = 100 * sum(WEIGHTS[e["severity"]] for e in errors) / words
        major = sum(e["severity"] != "minor" for e in errors)
        terms = 100 * sum(e["category"] == "terminology" for e in errors) / words
        return points, major, terms

    values = {key: per_clip(row) for key, row in cells.items()}

    def score(sample) -> tuple[dict, dict]:
        means = {}
        for model in models:
            for judge in judges:
                picked = [
                    values[model, judge, clips[i]]
                    for i in sample
                    if (model, judge, clips[i]) in values
                ]
                if picked:
                    means[model, judge] = np.mean(picked, axis=0)
        # log(rate) = text effect + judge effect; judge factors have a geometric mean of 1
        pairs = list(means)
        design = np.zeros((len(pairs) + 1, len(models) + len(judges)))
        target = np.zeros(len(pairs) + 1)
        for i, (model, judge) in enumerate(pairs):
            design[i, models.index(model)] = 1
            design[i, len(models) + judges.index(judge)] = 1
            target[i] = np.log(max(means[model, judge][0], 0.05))
        design[-1, len(models) :] = 1
        effects = np.linalg.lstsq(design, target, rcond=None)[0]
        factors = dict(zip(judges, np.exp(effects[len(models) :])))
        adjusted = {
            model: np.mean(
                [means[model, j] / factors[j] for j in judges if (model, j) in means], axis=0
            )
            for model in models
        }
        return adjusted, factors

    point, factors = score(range(len(clips)))
    rng = np.random.default_rng(1)
    boot = [score(rng.integers(0, len(clips), len(clips)))[0] for _ in range(3000)]

    print("Judge strictness factors:", {j: round(float(f), 2) for j, f in factors.items()})
    print(
        f"\n{'Model':20}{'Error points':>13}{'95% interval':>16}"
        f"{'Major/clip':>12}{'Terminology':>13}"
    )
    for model in sorted(models, key=lambda m: point[m][0]):
        low, high = np.percentile([b[model][0] for b in boot], [2.5, 97.5])
        points, major, terms = point[model]
        interval = f"{low:.2f}-{high:.2f}"
        print(f"{model:20}{points:13.2f}{interval:>16}{major:12.1f}{terms:13.2f}")


def _ter_counts(pair: tuple[str, str]) -> tuple[float, float]:
    result = sacrebleu.sentence_ter(pair[0], [pair[1]])
    return result.num_edits, result.ref_length


def reference_table(data: Path) -> None:
    truth = sorted((data / "ground_truth").glob("*.txt"))
    references = [" ".join(path.read_text(encoding="utf-8").split()) for path in truth]
    print(f"\n{'Model':20}{'BLEU':>8}{'chrF':>8}{'TER':>8}")
    with ProcessPoolExecutor() as pool:
        for folder in sorted((data / "translation_results").iterdir()):
            outputs = [
                " ".join((folder / path.name).read_text(encoding="utf-8").split()) for path in truth
            ]
            counts = list(pool.map(_ter_counts, zip(outputs, references)))
            ter = 100 * sum(c[0] for c in counts) / sum(c[1] for c in counts)
            bleu = sacrebleu.corpus_bleu(outputs, [references]).score
            chrf = sacrebleu.corpus_chrf(outputs, [references]).score
            print(f"{folder.name:20}{bleu:8.1f}{chrf:8.1f}{ter:8.1f}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--judgements", type=Path, default=BASE / "results/judgements.jsonl")
    parser.add_argument("--skip-reference-metrics", action="store_true")
    args = parser.parse_args()
    all_rows = [json.loads(x) for x in args.judgements.read_text(encoding="utf-8").splitlines()]
    for label, data in data_sets().items():
        print(f"\n===== Set {label} =====")
        mqm_table([row for row in all_rows if row["set"] == label])
        if not args.skip_reference_metrics:
            reference_table(data)
