"""Shared observability primitives for gaik components.

Exposes a uniform ``UsageRecord`` (tokens, duration, derived cost) plus
provider-specific normalizers and a small timing helper. Components
that call an LLM should report results via these types so downstream
consumers (logging, dashboards, compliance pipelines) get a consistent
shape regardless of which component produced the call. ``llm_span`` turns a
call into an OpenTelemetry span when tracing is switched on, with an OTLP
endpoint or ``GAIK_TRACING=true`` and never by what is installed alone
(``gaik.observability.tracing`` says exactly when).
"""

from .pricing import (
    ANTHROPIC_PRICING_PER_M,
    GEMINI_PRICING_PER_M,
    OPENAI_PRICING_PER_M,
    Provider,
    compute_cost_usd,
    lookup_price,
)
from .providers import openai_usage_to_dict, sdk_usage
from .timing import measure_duration
from .tracing import (
    LLMCallSpan,
    ModuleRun,
    component_scope,
    config_version,
    in_module_run,
    llm_span,
    module_span,
    provider_of,
    record_request,
    record_response,
    text_length,
)
from .usage import UsageRecord, build_usage_record

__all__ = [
    "ANTHROPIC_PRICING_PER_M",
    "GEMINI_PRICING_PER_M",
    "LLMCallSpan",
    "ModuleRun",
    "OPENAI_PRICING_PER_M",
    "Provider",
    "UsageRecord",
    "build_usage_record",
    "component_scope",
    "compute_cost_usd",
    "config_version",
    "in_module_run",
    "llm_span",
    "lookup_price",
    "measure_duration",
    "module_span",
    "openai_usage_to_dict",
    "provider_of",
    "record_request",
    "record_response",
    "sdk_usage",
    "text_length",
]
