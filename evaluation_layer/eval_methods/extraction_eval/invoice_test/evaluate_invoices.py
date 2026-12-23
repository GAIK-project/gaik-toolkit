"""Extract 15 invented invoices with GAIK and compare every field with the correct answer.

    python evaluate_invoices.py --env-file .env           # all models, three runs
    python evaluate_invoices.py --models azure:gpt-6-luna --setups text-rules --runs 1
    python evaluate_invoices.py --summary                 # tables from the saved answers, no model calls
    python evaluate_invoices.py --misses                  # every wrong field, no model calls

Setups (--setups; text-rules is the published one, the others are for comparison):
    text-names    PyMuPDFParser reads the text, DataExtractor gets only the field names
    text-rules    the same text and the same schema, with a rule for every field
    multimodal-names, multimodal-rules
                  the same two, but MultimodalParser turns the page image into Markdown first,
                  with the same model that extracts
    vision-rules  VisionExtractor gets the page image and the PDF's text, with the same rules

The scores are the ones of ../evaluate.py: precision, recall, F1, exact match rate (EMR) and
semantic match rate (SMR). The description of a line is right when its embedding is similar
enough to the correct text (--threshold); every other field must have exactly the correct value.

The text setups skip the two scanned invoices, which have no text to read. Finished runs in results/ are not run again: delete a file to repeat it.

Needs gaik[extract,parser], for the other setups also [multimodal-parser,vision-extract], and the keys of the providers in use.
"""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
import time
from collections import Counter, defaultdict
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
SETUPS = ("text-names", "text-rules", "multimodal-names", "multimodal-rules", "vision-rules")
EFFORT = "low"
THRESHOLD = 0.50  # the same as for the incident reports in ../evaluate.py
EMBEDDING_MODEL = "text-embedding-3-large"

HEADER = {
    "invoice_number": "str",
    "invoice_date": "date",
    "due_date": "date",
    "supplier": "str",
    "customer": "str",
    "purchase_order": "str",
    "currency": "str",
    "net_total": "decimal",
    "vat_total": "decimal",
    "total": "decimal",
}
LINE = {
    "description": "str",
    "quantity": "decimal",
    "unit": "str",
    "unit_price": "decimal",
    "vat_rate": "float",  # gaik returns "20%" in a decimal field as empty
    "line_total": "decimal",
}

NAMES = f"""Extract the data of this invoice.
Invoice: {", ".join(HEADER)}.
line_items, one entry for each line: {", ".join(LINE)}."""

RULES = """Extract the data of this invoice.

Invoice:
- invoice_number: the number of this invoice or credit note, as printed.
- invoice_date: the date of the invoice, as YYYY-MM-DD. On invoices from the United States the month is printed first.
- due_date: the last day of payment, as YYYY-MM-DD, only when a date is printed. When only payment terms are given (for example "30 days"), leave it empty and do not calculate a date.
- supplier: the name of the company that sends the invoice, without the address.
- customer: the name of the company that is invoiced, without the address. It is not the delivery address.
- purchase_order: the customer's order number. Not the supplier's own order number, a customer number or a payment reference. Empty when there is none.
- currency: the three-letter code, for example EUR.
- net_total: the total without VAT, after all discounts.
- vat_total: the VAT or sales tax of the whole invoice.
- total: the total with VAT, before advance payments are taken off.

line_items, one entry for each invoiced product, service or fee. Headings, subtotals and carried-forward rows are not entries.
- description: the text of the line without the item code. Join a text that continues on the next row.
- quantity: the quantity that is invoiced now, not the ordered or remaining quantity.
- unit: the unit as printed.
- unit_price: the price of one unit without VAT, before discount. When the price is given for 100 units, divide it by 100.
- vat_rate: the VAT or sales tax rate as a percentage, for example 20. When the rate is given only for the whole invoice, use it on every line.
- line_total: the amount of the line without VAT, after the discount of the line.

On a credit note, quantity, line_total, net_total, vat_total and total are negative, also when they are printed without a minus sign. unit_price stays positive."""


def schema():
    """One schema for all setups, so that only the instructions differ."""
    from gaik.software_components.extractor.schema import (
        ChildRequirements,
        CompositeExtractionRequirements,
        ExtractionRequirements,
        FieldSpec,
        create_extraction_model,
    )
    from pydantic import ConfigDict, Field, create_model

    def fields(name: str, types: dict[str, str]) -> ExtractionRequirements:
        specs = [
            FieldSpec(field_name=n, field_type=t, description=n.replace("_", " "), nullable=True)
            for n, t in types.items()
        ]
        return ExtractionRequirements(use_case_name=name, fields=specs)

    header, line = fields("Invoice", HEADER), fields("InvoiceLine", LINE)
    requirements = CompositeExtractionRequirements(
        parent_requirements=header,
        children=[
            ChildRequirements(
                container_name="line_items", container_description="line items", requirements=line
            )
        ],
    )
    parent = create_extraction_model(header)
    columns = {n: (f.annotation, f) for n, f in parent.model_fields.items()}
    columns["line_items"] = (
        list[create_extraction_model(line)],
        Field(description="line items"),
    )
    model = create_model("Invoice_Extraction", __config__=ConfigDict(extra="forbid"), **columns)
    return model, requirements


def parse(provider: str, model: str, path: Path) -> str:
    """The invoice as Markdown, written by MultimodalParser."""
    from gaik.software_components.llm import get_llm_config
    from gaik.software_components.parsers.multimodal_parser import MultimodalParser

    config = {**get_llm_config(provider, model=model), "reasoning_effort": EFFORT}
    result = MultimodalParser(api_config=config, merge_table=True).parse(path)
    if result.truncated or not result.clean_markdown.strip():
        raise ValueError(f"incomplete Markdown for {path.name}")
    return result.clean_markdown


def extract(setup: str, provider: str, model: str, path: Path, markdown: str | None) -> dict:
    from gaik.software_components.llm import get_llm_config

    extraction_model, requirements = schema()
    config = get_llm_config(provider, model=model)
    if setup == "vision-rules":
        from gaik.software_components.vision_extractor import VisionExtractor

        extractor = VisionExtractor(api_config={**config, "reasoning_effort": EFFORT})
        return extractor.extract(
            file_paths=[path],
            user_requirements=RULES,
            extraction_model=extraction_model,
            requirements=requirements,
        ).data
    from gaik.software_components.extractor import DataExtractor

    if markdown is None:
        from gaik.software_components.parsers import PyMuPDFParser

        markdown = PyMuPDFParser().parse_document(str(path))["text_content"]
    extractor = DataExtractor(config, temperature=None, reasoning_effort=EFFORT)
    return extractor.extract(
        extraction_model=extraction_model,
        requirements=requirements,
        user_requirements=NAMES if setup.endswith("names") else RULES,
        documents=[markdown],
    )[0]


def with_retries(call, *args):
    for attempt in range(6):
        try:
            return call(*args)
        except Exception as error:  # rate limits and unreadable replies are tried again
            if attempt == 5:
                raise
            print(f"retry {call.__name__} {args[:3]}: {type(error).__name__}", file=sys.stderr)
            time.sleep(4 * 2**attempt)
    raise AssertionError


# --- comparison ---------------------------------------------------------------------------


def empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def plain(value) -> str:
    return re.sub(r"[\W_]+", " ", str(value).lower()).strip()


def same(field: str, expected, got) -> bool:
    if empty(expected) or empty(got):
        return empty(expected) and empty(got)
    if (HEADER | LINE)[field] in ("decimal", "float"):
        try:
            difference = abs(float(expected) - float(got))
        except (TypeError, ValueError):
            return False
        if field == "vat_rate":  # 0.2 and 20 both mean 20 %
            return min(difference, abs(float(expected) - 100 * float(got))) < 0.005
        return difference < (0.0005 if field == "unit_price" else 0.005)
    if field == "description":  # an item code beside the full text does no harm
        return plain(expected) in plain(got)
    return plain(expected) == plain(got)


def pair_lines(expected: list[dict], got: list[dict]) -> tuple[list, int]:
    """Give every correct line its best match by description or amount; count the rest."""
    left = list(got)
    pairs = []
    for line in expected:

        def score(candidate, line=line) -> tuple:
            text = same("description", line["description"], candidate.get("description"))
            try:
                amount = (
                    abs(abs(float(candidate["line_total"])) - abs(float(line["line_total"])))
                    < 0.005
                )
            except (KeyError, TypeError, ValueError):
                amount = False
            return text or amount, sum(same(f, line[f], candidate.get(f)) for f in LINE)

        best = max(left, key=score, default=None)
        if best is not None and score(best)[0]:
            left.remove(best)
            pairs.append((line, best))
        else:
            pairs.append((line, None))
    return pairs, len(left)


def compare(answers: dict, got: dict) -> dict:
    """Every field with its place, the correct value, the value found and whether it is right."""
    checks = [(f, "", answers[f], got.get(f), same(f, answers[f], got.get(f))) for f in HEADER]
    pairs, extra = pair_lines(answers["line_items"], got.get("line_items") or [])
    for line, found in pairs:
        for f in LINE:
            value = found.get(f) if found else None
            right = found is not None and same(f, line[f], value)
            checks.append((f, line["description"], line[f], value if found else "<no line>", right))
    return {"checks": checks, "extra_lines": extra}


def similarities(pairs: set[tuple[str, str]]) -> dict[tuple[str, str], float]:
    """Cosine similarity of each (correct, found) description; saved, so asked only once."""
    path = RESULTS / "similarities.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    known = {(a, b): value for a, b, value in rows}
    missing = sorted(pairs - known.keys())
    if missing:
        from openai import OpenAI

        texts = sorted({t for pair in missing for t in pair})
        reply = OpenAI().embeddings.create(model=EMBEDDING_MODEL, input=texts)
        vectors = dict(zip(texts, (d.embedding for d in reply.data), strict=True))
        for a, b in missing:  # the vectors have length 1
            known[a, b] = round(sum(x * y for x, y in zip(vectors[a], vectors[b], strict=True)), 4)
        rows = [[a, b, value] for (a, b), value in sorted(known.items())]
        text = json.dumps(rows, indent=1, ensure_ascii=False)
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
    return known


def judge_descriptions(scored: dict, threshold: float) -> None:
    """Replace the exact comparison of the descriptions with the comparison by meaning."""
    results = [result for rows in scored.values() for *_, result in rows]
    pairs = {
        (str(c[2]), str(c[3]))
        for result in results
        for c in result["checks"]
        if c[0] == "description" and c[3] != "<no line>" and not empty(c[3])
    }
    known = similarities({p for p in pairs if p[0] != p[1]})
    for result in results:
        result["checks"] = [
            (*c[:4], c[2] == c[3] or known.get((str(c[2]), str(c[3])), 0) >= threshold)
            if c[0] == "description"
            else c
            for c in result["checks"]
        ]


def metrics(rows: list) -> dict[str, float]:
    """The scores of ../evaluate.py over all fields of the given results."""
    n = Counter()
    for *_, result in rows:
        for field, _, expected, got, right in result["checks"]:
            kind = "semantic" if field == "description" else "exact"
            n[kind] += 1
            n[kind + " right"] += right
            missing = empty(got) or got == "<no line>"
            if right:
                n["TN" if empty(expected) else "TP"] += 1
            else:  # a wrong value counts as FP and as FN
                n["FP"] += not missing
                n["FN"] += not empty(expected)
        n["FP"] += result["extra_lines"] * len(LINE)
    precision = n["TP"] / ((n["TP"] + n["FP"]) or 1)
    recall = n["TP"] / ((n["TP"] + n["FN"]) or 1)
    return {
        "Precision": precision,
        "Recall": recall,
        "F1": 2 * precision * recall / ((precision + recall) or 1),
        "EMR": n["exact right"] / (n["exact"] or 1),
        "SMR": n["semantic right"] / (n["semantic"] or 1),
    }


# --- runs and tables ----------------------------------------------------------------------


def result_file(setup: str, model: str, run: int) -> Path:
    return RESULTS / f"{setup}_{model}_run{run}.json"


def run_all(args, invoices: list[dict]) -> None:
    jobs = []
    for run in range(1, args.runs + 1):
        for setup in args.setups:
            for provider, model in (m.split(":", 1) for m in args.models):
                if result_file(setup, model, run).exists():
                    continue
                jobs += [
                    (setup, provider, model, run, i["file"])
                    for i in invoices
                    if not setup.startswith("text") or not i["scanned"]
                ]
    wanted = Counter((s, m, r) for s, _, m, r, _ in jobs)
    answers: dict[tuple, dict] = defaultdict(dict)
    RESULTS.mkdir(exist_ok=True)

    # One Markdown version of each invoice per model and run, shared by both multimodal setups
    parses = {(p, m, r) for s, p, m, r, _ in jobs if s.startswith("multimodal")}
    markdown = {}

    def parsed_file(model: str, run: int) -> Path:
        return RESULTS / "parsed" / f"{model}_run{run}.json"

    def read(job):
        provider, model, _, name = job
        return job, with_retries(parse, provider, model, HERE / "invoices" / name)

    def one(job):
        setup, provider, model, run, name = job
        text = markdown[model, run][name] if setup.startswith("multimodal") else None
        return job, with_retries(extract, setup, provider, model, HERE / "invoices" / name, text)

    log = sys.stdout
    with contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(args.workers) as pool:
        todo = []
        for provider, model, run in sorted(parses):
            if parsed_file(model, run).exists():
                saved = parsed_file(model, run).read_text(encoding="utf-8")
                markdown[model, run] = json.loads(saved)
            else:
                todo += [(provider, model, run, i["file"]) for i in invoices]
        for (_, model, run, name), text in pool.map(read, todo):
            markdown.setdefault((model, run), {})[name] = text
        for _, model, run in parses:
            parsed_file(model, run).parent.mkdir(exist_ok=True)
            text = json.dumps(markdown[model, run], indent=1, ensure_ascii=False)
            parsed_file(model, run).write_text(text + "\n", encoding="utf-8", newline="\n")
        for (setup, _, model, run, name), data in pool.map(one, jobs):
            key = (setup, model, run)
            answers[key][name] = data
            if len(answers[key]) == wanted[key]:
                text = json.dumps(answers[key], indent=1, ensure_ascii=False, default=float)
                result_file(*key).write_text(text + "\n", encoding="utf-8", newline="\n")
                print("done", *key, file=log, flush=True)


def load(invoices: list[dict]) -> dict:
    """{(setup, model): [(invoice, run, comparison), ...]} from the saved answers."""
    by_file = {i["file"]: i for i in invoices}
    scored = defaultdict(list)
    for path in sorted(RESULTS.glob("*_run*.json")):
        setup, model, run = path.stem.split("_")
        for name, got in json.loads(path.read_text(encoding="utf-8")).items():
            scored[setup, model].append(
                (by_file[name], run, compare(by_file[name]["answers"], got))
            )
    return scored


def summary(scored: dict) -> None:
    order = [m.split(":")[1] for m in MODELS]
    models = sorted({m for _, m in scored}, key=lambda m: order.index(m) if m in order else 99)
    for title, scanned in (("13 invoices with text", False), ("2 scanned invoices", True)):
        part = {
            key: [row for row in rows if row[0]["scanned"] == scanned]
            for key, rows in scored.items()
        }
        if not any(part.values()):
            continue
        print(f"\n## {title}\n\nAll models together\n")
        print("| Setup | Precision | Recall | F1 | EMR | SMR |\n|---|--:|--:|--:|--:|--:|")
        for setup in SETUPS:
            rows = [row for (s, _), found in part.items() if s == setup for row in found]
            if rows:
                cells = " | ".join(f"{100 * v:.2f}%" for v in metrics(rows).values())
                print(f"| {setup} | {cells} |")
        for name in ("F1", "Precision", "Recall"):
            print(f"\n{name} per model\n\n| Setup | {' | '.join(models)} |")
            print("|---|" + "--:|" * len(models))
            for setup in SETUPS:
                if any(part.get((setup, m)) for m in models):
                    cells = [
                        f"{100 * metrics(part[setup, m])[name]:.2f}%"
                        if part.get((setup, m))
                        else ""
                        for m in models
                    ]
                    print(f"| {setup} | {' | '.join(cells)} |")


def misses(scored: dict) -> None:
    found = Counter()
    for (setup, model), rows in scored.items():
        for invoice, _, result in rows:
            for field, line, expected, got, right in result["checks"]:
                if not right:
                    found[
                        setup, invoice["file"][:2], field, line[:30], str(expected), str(got), model
                    ] += 1
            if result["extra_lines"]:
                found[
                    setup,
                    invoice["file"][:2],
                    "extra lines",
                    "",
                    "",
                    str(result["extra_lines"]),
                    model,
                ] += 1
    for key, n in sorted(found.items()):
        print(f"{n}x", " | ".join(key))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--models", nargs="+", default=MODELS, help="provider:model")
    parser.add_argument("--setups", nargs="+", default=["text-rules"], choices=SETUPS)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--misses", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    invoices = json.loads((HERE / "answers.json").read_text(encoding="utf-8"))
    if args.env_file:
        from dotenv import load_dotenv

        load_dotenv(args.env_file)
    if not (args.summary or args.misses):
        run_all(args, invoices)
    scored = load(invoices)
    scored = {key: rows for key, rows in scored.items() if key[0] in args.setups}
    judge_descriptions(scored, args.threshold)
    (misses if args.misses else summary)(scored)


if __name__ == "__main__":
    main()
