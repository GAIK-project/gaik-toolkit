import pytest
from gaik.observability.pricing import cached_input_correction_usd, lookup_price


@pytest.mark.parametrize("provider", ["openai", "azure"])
def test_gpt6_standard_short_context_estimate(provider):
    assert lookup_price(provider, "gpt-6-luna") == (0.10, 0.50)
    assert lookup_price(provider, "gpt-6-sol") == (2.0, 10.0)
    assert lookup_price(provider, "gpt-6.1-sol") == (2.0, 10.0)
    assert lookup_price(provider, "gpt-6-astra") == (10.0, 50.0)


def test_native_provider_aliases_preserve_pricing():
    assert lookup_price("vertex", "gemini-2.5-flash") == lookup_price("google", "gemini-2.5-flash")
    assert lookup_price("anthropic_foundry", "claude-sonnet-4-6") == lookup_price(
        "claude", "claude-sonnet-4-6"
    )


def test_gemini_4_hydrogen_list_price():
    assert lookup_price("vertex", "gemini-4-hydrogen") == (1.50, 7.50)


def test_custom_endpoint_does_not_inherit_model_vendors_price():
    assert lookup_price("aitta", "gpt-6-luna") == (0.0, 0.0)
    assert lookup_price("openai_compatible", "gpt-6-luna") == (0.0, 0.0)


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("claude-sonnet-5", (2.00, 10.00)),
        ("claude-sonnet-5-6", (2.00, 10.00)),
        ("claude-opus-5-5", (4.00, 20.00)),
        ("claude-opus-5-6", (4.00, 20.00)),
        ("claude-opus-5", (5.00, 25.00)),
        ("claude-opus-4-8", (5.00, 25.00)),
        ("claude-opus-4-7", (5.00, 25.00)),
        ("claude-fable-5-1", (10.00, 50.00)),
        ("claude-haiku-5-5", (0.10, 0.50)),
        ("claude-fable-5", (10.00, 50.00)),
        ("claude-fable-5-2", (8.00, 40.00)),
        ("claude-fable-5-2-20261120", (8.00, 40.00)),
        ("claude-fable-5-2@20261120", (8.00, 40.00)),
        ("claude-mythos-5", (10.00, 50.00)),
        ("claude-mythos-5-1", (10.00, 50.00)),
        ("claude-mythos-5-2", (8.00, 40.00)),
        ("claude-haiku-4-5", (1.00, 5.00)),
        ("claude-opus-4-1", (15.00, 75.00)),
    ],
)
def test_claude_list_prices_in_parser_and_judge_tables(model, rates):
    # The judge kept its own Claude copy, which drifted: Haiku 4.5 and Opus 4.7
    # at older models' prices, Sonnet 5 and Opus 5.5 missing and so "free".
    from gaik.software_components.validators.llm_judge.pricing import lookup_judge_price

    assert lookup_price("anthropic_foundry", model) == rates
    assert lookup_judge_price(model) == rates


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("gpt-5.5", (5.00, 30.00)),
        ("gpt-5.4", (2.50, 15.00)),
        ("gpt-5.4-mini", (0.75, 4.50)),
        ("gpt-5-mini", (0.25, 2.00)),
        ("gpt-5.1", (1.25, 10.00)),
    ],
)
def test_openai_list_prices_agree_between_parser_and_judge(model, rates):
    # OpenAI list prices, checked 2026-09-27. The judge's own copy had gpt-5.5
    # at 3/15, gpt-5.4 at 2.5/10 and gpt-5.4-mini at 0.25/2; the shared table
    # had gpt-5-mini at 0.75/4.5.
    from gaik.software_components.validators.llm_judge.pricing import lookup_judge_price

    assert lookup_price("openai", model) == rates
    assert lookup_judge_price(model) == rates


@pytest.mark.parametrize(
    ("provider", "model", "read", "input_rate"),
    [
        ("anthropic", "claude-opus-5", 0.1, 5.00),
        ("claude", "claude-haiku-4-5-20251001", 0.1, 1.00),
        ("anthropic_foundry", "claude-sonnet-4-6", 0.1, 3.00),
        ("anthropic", "claude-opus-5-5", 0.05, 4.00),
        ("anthropic", "claude-opus-5-6", 0.05, 4.00),
        ("anthropic", "claude-sonnet-5-6", 0.05, 2.00),
        ("anthropic", "claude-fable-5-1", 0.025, 10.00),
        ("anthropic", "claude-fable-5-2", 0.025, 8.00),
        ("anthropic", "claude-fable-5-2-20261120", 0.025, 8.00),
        ("anthropic", "claude-fable-5", 0.1, 10.00),
        ("anthropic", "claude-mythos-5", 0.1, 10.00),
        ("anthropic", "claude-mythos-5-1", 0.025, 10.00),
        ("anthropic", "claude-mythos-5-2", 0.025, 8.00),
    ],
)
def test_claude_cached_input_is_priced_at_its_cache_rates(provider, model, read, input_rate):
    # Cached input first billed at the input rate: 1000 reads and 200 writes.
    correction = cached_input_correction_usd(provider, model, 1000, 200)
    full = 1200 * input_rate / 1e6
    assert full + correction == pytest.approx((1000 * read + 200 * 1.25) * input_rate / 1e6)


def test_claude_s_one_hour_cache_writes_cost_twice_the_input_rate():
    # 200 writes, 80 of them to the 1-hour cache; claude-opus-5 at 5.00 input.
    correction = cached_input_correction_usd("anthropic", "claude-opus-5", 0, 200, 80)
    full = 200 * 5.00 / 1e6
    assert full + correction == pytest.approx((120 * 1.25 + 80 * 2.0) * 5.00 / 1e6)


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", "gpt-4.1"), ("google", "gemini-2.5-flash"), ("anthropic", "unknown-model")],
)
def test_other_cached_input_keeps_the_input_rate(provider, model):
    assert cached_input_correction_usd(provider, model, 1000, 200) == 0.0


def test_litellm_prices_a_gemini_model_by_its_service_prefix():
    from gaik.observability.pricing import GEMINI_PRICING_PER_M, lookup_price

    assert (
        lookup_price("litellm", "vertex_ai/gemini-2.5-flash")
        == (GEMINI_PRICING_PER_M["gemini-2.5-flash"])
    )


def test_litellm_prices_a_plain_gemini_name_like_vertex():
    from gaik.observability.pricing import lookup_price

    assert lookup_price("litellm", "gemini-2.5-flash") == lookup_price("vertex", "gemini-2.5-flash")


def test_litellm_leaves_an_unknown_service_or_plain_name_unpriced():
    from gaik.observability.pricing import lookup_price

    assert lookup_price("litellm", "bedrock/gemini-2.5-flash") == (0.0, 0.0)
    assert lookup_price("litellm", "gpt-6-sol") == (0.0, 0.0)
    assert lookup_price("litellm", "azure/gpt-6-sol") == (0.0, 0.0)


@pytest.mark.parametrize(
    "model", ["claude-sonnet-5-5", "anthropic/claude-sonnet-5-5", "azure_ai/claude-sonnet-5-5"]
)
def test_litellm_prices_claude_like_the_claude_connector(model):
    assert lookup_price("litellm", model) == lookup_price("anthropic", "claude-sonnet-5-5")


def test_litellm_leaves_a_foundry_name_that_is_not_claude_unpriced():
    assert lookup_price("litellm", "azure_ai/my-deployment") == (0.0, 0.0)


@pytest.mark.parametrize("model", ["claude-opus-5-5", "azure_ai/claude-opus-5-5"])
def test_litellm_prices_claudes_cache_like_the_claude_connector(model):
    expected = cached_input_correction_usd("anthropic", "claude-opus-5-5", 1000, 200, 50)

    assert expected != 0.0
    assert cached_input_correction_usd("litellm", model, 1000, 200, 50) == expected


def test_litellm_leaves_other_cached_input_at_the_input_rate():
    assert cached_input_correction_usd("litellm", "gemini-2.5-flash", 1000, 200) == 0.0
