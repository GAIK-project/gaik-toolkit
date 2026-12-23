"""Live check of WebResearcher in each mode whose credentials are set.

Runs one small research request per mode and prints, for each, the searches,
the sources, how many quotes were verified and the document. Results are saved
under ``output/web_research/``.

    # searxng mode: a SearXNG with the JSON format on, and any gaik provider
    export SEARXNG_URL=http://localhost:8888
    # openai mode: OPENAI_API_KEY (or LLM_PROVIDER=azure with its variables)
    # claude mode: ANTHROPIC_API_KEY
    cd implementation_layer/examples/software_components/web_research
    uv run python web_research_live_check.py
    uv run python web_research_live_check.py --modes searxng --provider anthropic

Each run makes real, billed model calls (a few cents per mode with small models).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from gaik.software_components.llm import get_llm_config
from gaik.software_components.web_research import ResearchRequest, WebResearcher

REQUEST = ResearchRequest(
    instructions=(
        "Who can get Kela's general housing allowance (yleinen asumistuki), and how "
        "is it applied for? Answer in English."
    ),
    domains=["kela.fi"],
    country="FI",
    max_searches=3,
    max_sources=4,
)

MODE_PROVIDERS = {"openai": ("openai", "azure"), "claude": ("anthropic", "anthropic_foundry")}


def config_for(mode: str, provider: str | None) -> dict | None:
    names = [provider] if provider else []
    if mode in MODE_PROVIDERS:
        names = [p for p in MODE_PROVIDERS[mode] if not provider or p == provider]
    elif not names:
        names = [os.getenv("LLM_PROVIDER") or "", "anthropic", "openai", "azure", "google"]
    for name in names:
        if not name:
            continue
        try:
            return get_llm_config(name)
        except (ValueError, KeyError):
            continue
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modes", default="searxng,openai,claude")
    parser.add_argument("--provider", default=None, help="provider for searxng mode")
    parser.add_argument("--model", default=None)
    parser.add_argument("--searxng-url", default=os.getenv("SEARXNG_URL", "http://localhost:8888"))
    parser.add_argument("--prompt", default=None, help="a free-text prompt instead of the default")
    parser.add_argument("--max-searches", type=int, default=None)
    parser.add_argument("--max-sources", type=int, default=None)
    parser.add_argument(
        "--no-grounding", action="store_true", help="skip the extra call per unverified claim"
    )
    args = parser.parse_args()
    out = Path("output/web_research")
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for mode in [m.strip() for m in args.modes.split(",") if m.strip()]:
        config = config_for(mode, args.provider if mode == "searxng" else None)
        if config is None:
            print(f"\n=== {mode}: skipped, no credentials for it")
            continue
        print(f"\n=== {mode}: {config['provider']} {args.model or config.get('model')}")
        try:
            with WebResearcher(
                config,
                mode=mode,
                model=args.model,
                searxng_url=args.searxng_url if mode == "searxng" else None,
                grounding=not args.no_grounding,
            ) as researcher:
                request = researcher.parse_prompt(args.prompt) if args.prompt else REQUEST
                limits = {
                    key: value
                    for key, value in (
                        ("max_searches", args.max_searches),
                        ("max_sources", args.max_sources),
                    )
                    if value
                }
                if limits:
                    request = request.model_copy(update=limits)
                result = researcher.run(request, on_event=lambda k, d: print(f"  {k}: {d}"))
        except Exception as exc:  # noqa: BLE001 - report and go on to the next mode
            failures += 1
            print(f"  FAILED: {type(exc).__name__}: {exc}")
            continue
        verified = len(result.verified_evidence())
        print(
            f"  searches={len(result.queries)} sources={len(result.sources)} "
            f"quotes verified={verified}/{len(result.evidence)} findings={len(result.findings)} "
            f"time={result.duration_s}s usage={result.usage}"
        )
        result.save(out / f"{mode}.json")
        result.save(out / f"{mode}.md")
        result.save_sources(out / f"{mode}_sources")
        print(result.to_markdown())
        if not result.findings:
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
