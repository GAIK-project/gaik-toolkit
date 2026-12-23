"""Token pricing tables shared across gaik components.

Rates are USD per million tokens in ``(input, output)`` order. Reasoning /
thinking tokens are billed at the output rate across all three providers.

GPT-6 rates verified 2026-09-25, the other OpenAI rows 2026-09-27 (standard, short
context; Azure contracts may differ).
Claude rates verified 2026-09-27 (list price; Claude on Microsoft Foundry bills the same).
Other sources (2026-03-25):
- OpenAI: https://developers.openai.com/api/docs/pricing
- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- Google Gemini: https://ai.google.dev/gemini-api/docs/pricing

Tables use prefix matching (see :func:`lookup_price`) so that sibling models
like ``gemini-3.1-flash`` vs ``gemini-3.1-flash-lite`` resolve to the right
row regardless of date suffixes.
"""

from __future__ import annotations

from typing import Literal, TypeVar

_Row = TypeVar("_Row")

Provider = Literal[
    "openai",
    "azure",
    "claude",
    "anthropic",
    "anthropic_foundry",
    "google",
    "vertex",
    "aitta",
    "openai_compatible",
    "litellm",
]

OPENAI_PRICING_PER_M: dict[str, tuple[float, float]] = {
    "gpt-6-astra": (10.00, 50.00),
    "gpt-6.1-sol": (2.00, 10.00),
    "gpt-6-sol": (2.00, 10.00),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-5.6-sol": (4.00, 20.00),
    "gpt-5.5-deployment": (5.00, 30.00),
    "gpt-5.5": (5.00, 30.00),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5.4-mini": (0.75, 4.50),
    "gpt-5.4-nano": (0.20, 1.25),
    "gpt-5.4": (2.50, 15.00),
    "gpt-5.1": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1": (2.00, 8.00),
    "o3-mini": (1.10, 4.40),
    "o4-mini": (1.10, 4.40),
}

ANTHROPIC_PRICING_PER_M: dict[str, tuple[float, float]] = {
    # "claude-fable-5" also covers Fable 5.1, which has the same price; Fable 5.2
    # costs less (verified 2026-12-03). Each Mythos model costs what its Fable does.
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5": (10.00, 50.00),
    "claude-mythos-5-2": (8.00, 40.00),
    "claude-mythos-5": (10.00, 50.00),
    # Opus 5.6 and Sonnet 5.6 (priced by "claude-sonnet-5") verified 2026-12-22.
    "claude-opus-5-6": (4.00, 20.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    # Without these rows Opus 4.7 / 4.8 match "claude-opus-4" at 15 / 75.
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    # Prompts up to 100K tokens; longer ones bill 0.50 / 2.50 (verified 2026-11-24).
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-haiku-3-5": (0.80, 4.00),
    "claude-haiku-3": (0.25, 1.25),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-sonnet-3": (3.00, 15.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-opus-4-5": (5.00, 25.00),
    "claude-opus-4-1": (15.00, 75.00),
    "claude-opus-4": (15.00, 75.00),
}

#: Claude's prompt cache, priced as multiples of the base input rate (verified
#: 2026-12-03 against the Anthropic pricing page above): a 5-minute cache write
#: costs 1.25x, a 1-hour write 2x and a cache read 0.1x, less on the models listed
#: in ``ANTHROPIC_CACHE_READ_MULTIPLIER`` (longest prefix wins).
ANTHROPIC_CACHE_WRITE_MULTIPLIER = 1.25
ANTHROPIC_CACHE_WRITE_1H_MULTIPLIER = 2.0
ANTHROPIC_CACHE_READ_DEFAULT = 0.1
ANTHROPIC_CACHE_READ_MULTIPLIER: dict[str, float] = {
    "claude-fable-5-1": 0.025,
    "claude-fable-5-2": 0.025,
    "claude-mythos-5-1": 0.025,
    "claude-mythos-5-2": 0.025,
    "claude-opus-5-5": 0.05,
    "claude-opus-5-6": 0.05,
    "claude-sonnet-5-5": 0.05,
    "claude-sonnet-5-6": 0.05,
}

GEMINI_PRICING_PER_M: dict[str, tuple[float, float]] = {
    # Verified 2026-12-14; text and audio input cost the same.
    "gemini-4-hydrogen": (1.50, 7.50),
    # 3.8 and 3.6 Flash: 0.75 / 3.75 through 2026-12-31, then 1.50 / 7.50 (Gemini API pricing page).
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3-flash": (0.50, 3.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.1-pro": (2.00, 12.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
}

_TABLE_BY_PROVIDER: dict[Provider, dict[str, tuple[float, float]]] = {
    "openai": OPENAI_PRICING_PER_M,
    "azure": OPENAI_PRICING_PER_M,
    "claude": ANTHROPIC_PRICING_PER_M,
    "anthropic": ANTHROPIC_PRICING_PER_M,
    "anthropic_foundry": ANTHROPIC_PRICING_PER_M,
    "google": GEMINI_PRICING_PER_M,
    "vertex": GEMINI_PRICING_PER_M,
}


def lookup_price(provider: Provider, model: str) -> tuple[float, float]:
    """Return ``(input_per_M, output_per_M)`` USD rates for a model.

    Uses longest-prefix matching so ``gemini-3.1-flash-lite-preview`` resolves
    to the ``gemini-3.1-flash-lite`` row rather than ``gemini-3-flash``.
    Returns ``(0.0, 0.0)`` if no prefix matches — caller should treat that as
    "pricing unknown" and still report zero cost.
    """
    if provider == "litellm":
        table, model = _litellm_table(model)
    else:
        table = _TABLE_BY_PROVIDER.get(provider, {})
    return _longest_prefix(table, model, (0.0, 0.0))


#: LiteLLM's service prefixes priced here: the Gemini and Anthropic ones, whose model
#: names are the vendor's own. Others stay unpriced, as an Azure deployment name need
#: not be a model; on Microsoft Foundry (``azure_ai``) only a ``claude-`` name is priced.
_LITELLM_TABLES: dict[str, dict[str, tuple[float, float]]] = {
    "vertex_ai": GEMINI_PRICING_PER_M,
    "gemini": GEMINI_PRICING_PER_M,
    "anthropic": ANTHROPIC_PRICING_PER_M,
}


def _litellm_table(model: str) -> tuple[dict[str, tuple[float, float]], str]:
    """The table a LiteLLM model bills by, and its name without the service prefix.

    A plain name (sent with ``litellm_provider``) is priced only when it is a
    Gemini or Claude model, whose names no other table shares. Claude on
    Microsoft Foundry bills as Claude on Anthropic's API.
    """
    if "/" in model:
        service, name = model.split("/", 1)
        if service == "azure_ai" and name.startswith("claude-"):
            return ANTHROPIC_PRICING_PER_M, name
        return _LITELLM_TABLES.get(service, {}), name
    if model.startswith("gemini-"):
        return GEMINI_PRICING_PER_M, model
    return (ANTHROPIC_PRICING_PER_M if model.startswith("claude-") else {}), model


def _longest_prefix(table: dict[str, _Row], model: str, default: _Row) -> _Row:
    """The row of ``table`` under the longest key ``model`` starts with, else ``default``."""
    matches = [prefix for prefix in table if model.startswith(prefix)]
    return table[max(matches, key=len)] if matches else default


def compute_cost_usd(
    provider: Provider,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Compute cost in USD for a completed call.

    ``output_tokens`` should already include reasoning/thinking tokens —
    these are billed at the output rate.
    """
    input_rate, output_rate = lookup_price(provider, model)
    return (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000


def cached_input_correction_usd(
    provider: Provider,
    model: str,
    cache_read_tokens: int,
    cache_write_tokens: int,
    hour_write_tokens: int = 0,
) -> float:
    """What to add to a cost that billed cached input at the base input rate.

    For Claude models, also through LiteLLM: cache reads cost a fraction of the base input rate and
    cache writes 1.25 times it (the 5-minute cache), or 2 times it for the
    ``hour_write_tokens`` among ``cache_write_tokens`` (the 1-hour cache). When
    a response reports only the writes' total, all of them count as 5-minute
    writes, which underestimates 1-hour ones. ``0.0`` for other providers,
    whose cached input stays at the base input rate in the estimate (an
    overestimate), and for models without a price.
    """
    if provider == "litellm":
        table, name = _litellm_table(model)
    else:
        table, name = _TABLE_BY_PROVIDER.get(provider), model
    if table is not ANTHROPIC_PRICING_PER_M:
        return 0.0
    input_rate, _ = lookup_price(provider, model)
    if not input_rate:
        return 0.0
    read = _longest_prefix(ANTHROPIC_CACHE_READ_MULTIPLIER, name, ANTHROPIC_CACHE_READ_DEFAULT)
    extra = (
        cache_read_tokens * (read - 1.0)
        + cache_write_tokens * (ANTHROPIC_CACHE_WRITE_MULTIPLIER - 1.0)
        + hour_write_tokens
        * (ANTHROPIC_CACHE_WRITE_1H_MULTIPLIER - ANTHROPIC_CACHE_WRITE_MULTIPLIER)
    )
    return extra * input_rate / 1_000_000
