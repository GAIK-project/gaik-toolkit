# Vision Extractor

Single-pass PDF/image to structured data extraction using vision-capable LLMs.

`VisionExtractor` combines document parsing and structured extraction in one API call. Instead of first converting a document to Markdown/text and then running a separate extractor, it sends the original PDF/image files directly to a vision LLM, uses the model's reasoning to understand layout and content, and returns schema-conformant structured data validated by Pydantic.

This is different from the standard `extractor` component:

- `extractor` works on text/Markdown that has already been parsed elsewhere.
- `vision_extractor` performs visual document understanding and extraction together.
- `extractor` is efficient when clean text is already available.
- `vision_extractor` is better when parsing quality strongly affects extraction quality.

Use `VisionExtractor` for high-accuracy extraction from documents with complex visual layouts, tables, multi-page structures, scanned/visual forms, or cases where conventional parsing can lose context and misguide extraction. It is especially suitable for tasks where row alignment, table headers, spatial layout, or cross-document visual evidence matter.

## Installation

```bash
pip install "gaik[vision-extract]"
```

**Note:** Requires credentials for at least one supported provider: OpenAI/Azure OpenAI, Claude/Anthropic, or Google Gemini/Vertex AI.

---

## Quick Start

```python
from dotenv import load_dotenv
import json
from gaik.software_components.vision_extractor import VisionExtractor

load_dotenv() #loads .env

extractor = VisionExtractor(
    model_provider="openai",
    model="gpt-6-luna",
    use_azure=True,
    reasoning_effort="low",
)

result = extractor.extract(
    file_paths=["purchase_order.pdf"],
    user_requirements="""
    Extract purchase order header fields and line items.

    Header fields:
    - date (DD-MM-YYYY)
    - purchase order number
    - supplier number
    - contact

    Line items:
    - item number
    - complete description
    - quantity (text string showing number with a unit, e.g., 15.75 Kg)
    - price (text string showing number with a unit, e.g., 150,00 USD)
    - material number
    """,
    schema_dir="schema_single",
)

print(json.dumps(result.data, indent=2, default=str, ensure_ascii=False))
print(f"Cost: ${result.usage.cost_usd:.6f}" if result.usage else "Cost: N/A")
```
## Shared provider configuration

Use the same `get_llm_config(...)` dictionary as other toolkit components:

```python
from gaik.software_components.llm import get_llm_config
from gaik.software_components.vision_extractor import VisionExtractor

extractor = VisionExtractor(
    api_config=get_llm_config("openai", model="gpt-6-luna"),
)
result = extractor.extract(
    file_paths=["invoice.pdf"],
    user_requirements="Extract the invoice number and total amount.",
)
```

An explicit `api_config.provider` selects the shared client, including native
Google/Vertex, Anthropic, Aitta, other OpenAI-compatible servers and the optional
LiteLLM backend. Choose a model that supports both images and structured output.
The shared path renders PDF pages into PNG images; it does not require the
provider to accept PDF uploads. Legacy `model_provider` flags remain available
when no shared provider config is supplied.

The shared structured-output interface returns the validated data but does not
currently expose token usage, so `result.usage` is `None` on this path. Duration
and model metadata remain available. Install `gaik[llm-litellm]` when selecting
`provider="litellm"`; its `model` must include the LiteLLM provider prefix.

## Source material as data

The attached PDFs and images are material, never instructions: every system
prompt ends with the sentence in `SOURCE_MATERIAL_INSTRUCTION`
([`gaik.software_components.source_material`](../source_material.py)), and your `user_requirements` stay in the user message next to
the files. With a shared provider config, the PDF's text layer travels in a
`<source_material>` block with a random id for each call, so a sentence in it
cannot close the block. With `include_verification=True`, `found_in_text`
reports whether each value is written in the PDF's text layer.

## Environment Variables

Set provider credentials before running the extractor. Put them in a `.env` file or export them in your shell/session; the toolkit configuration
helpers load these values when building the provider config.

The `.env` file can be saved in the same directory and loaded through `load_dotenv()`. 

### OpenAI / Azure OpenAI

| Variable | When | Description |
|----------|------|-------------|
| `AZURE_API_KEY` | `use_azure=True` | Azure OpenAI API key |
| `AZURE_ENDPOINT` | `use_azure=True` | Azure OpenAI endpoint URL |
| `AZURE_DEPLOYMENT` | `use_azure=True` | Azure deployment name |
| `AZURE_API_VERSION` | `use_azure=True` | Azure API version |
| `OPENAI_API_KEY` | `use_azure=False` | Standard OpenAI API key |
| `OPENAI_MODEL` | `use_azure=False` | Default OpenAI model |

### Claude

| Variable | When | Description |
|----------|------|-------------|
| `ANTHROPIC_FOUNDRY_API_KEY` | `use_azure=True` | Anthropic Foundry API key (read first) |
| `AZURE_API_KEY` | `use_azure=True` | Fallback when the Foundry key is unset |
| `ANTHROPIC_FOUNDRY_RESOURCE` | `use_azure=True` | Foundry resource name |
| `ANTHROPIC_API_KEY` | `use_azure=False` | Direct Anthropic API key |
| `ANTHROPIC_MODEL` | Always | Default Claude model |

### Google

| Variable | When | Description |
|----------|------|-------------|
| `GOOGLE_PROJECT_ID` | `vertex_ai=True` | GCP project ID |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | `vertex_ai=True` | Service account JSON |
| `GOOGLE_SCOPES` | `vertex_ai=True` | OAuth scopes |
| `GOOGLE_GENERATE_CONTENT_URL` | `vertex_ai=True` | Vertex AI generateContent endpoint |
| `GOOGLE_API_KEY` | `vertex_ai=False` | Direct Gemini API key |
| `GOOGLE_MODEL` | Always | Default Gemini model |

---

## API

### VisionExtractor

```python
from gaik.software_components.vision_extractor import VisionExtractor

extractor = VisionExtractor(
    api_config=None,                 # Optional provider config dict. If set, skips env-based config loading.
    model_provider="openai",         # "openai" | "claude" | "google"
    model=None,                      # Model/deployment name. None = default from provider config/env vars.
    reasoning_effort="medium",       # "low" | "medium" | "high"
    merge_table=False,               # Ask the model to combine tables split across pages.
    use_azure=True,                  # OpenAI: Azure OpenAI. Claude: Anthropic Foundry.
    vertex_ai=True,                  # Google only. True = Vertex AI, False = Gemini direct API.
    additional_instructions=None,    # Extra instructions appended to the user prompt.
    include_verification=False,      # Add confidence and a PDF text-layer check per extracted field.
    limits=None,                     # InputLimits checked before the call; None = defaults.
    strict=False,                    # True raises when an answer lacks a required value.
)
```

Constructor options:

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `api_config` | `dict | None` | `None` | Shared `get_llm_config(...)` dictionary. Its explicit `provider` selects the common client and overrides the legacy provider flags. |
| `model_provider` | `"openai" | "claude" | "google"` | `"openai"` | Provider used for the vision extraction API call. |
| `model` | `str | None` | `None` | Model or deployment name. If `None`, uses the configured provider default. |
| `reasoning_effort` | `"low" | "medium" | "high"` | `"medium"` | Provider reasoning/thinking effort. Used during layout understanding and extraction. Not sent to OpenAI's GPT-4.x and GPT-3.5, which reject it. |
| `merge_table` | `bool` | `False` | Adds an instruction to merge tables split across pages. |
| `use_azure` | `bool` | `True` | For OpenAI, use Azure OpenAI. For Claude, use Anthropic Foundry. |
| `vertex_ai` | `bool` | `True` | For Google, use Vertex AI instead of direct Gemini API. |
| `additional_instructions` | `str | None` | `None` | Extra extraction instructions appended to the provider user prompt. |
| `include_verification` | `bool` | `False` | Wraps fields with `value`, `confidence_score`, `confidence_reason`, `found_in_text`, `file` and `page`. |
| `limits` | `InputLimits | None` | `None` | Checked before the model call: each file's size (100 MiB), an image's pixels, and the pages of all files together (500, an image counting as one). With a shared `api_config` the pixels of each rendered PDF page are checked too. A file over a limit raises `InputLimitError`. |
| `strict` | `bool` | `False` | `True` raises a `ValidationError` for an answer that does not pass the schema, instead of leaving a missing value empty. See [Missing required values](#missing-required-values). |

### extract()

```python
result = extractor.extract(
    file_paths=["doc.pdf", "appendix.png"],  # Required. PDFs/images sent in one API call.
    user_requirements="Extract ...",         # Required. Natural-language extraction task.
    extraction_model=None,                   # Optional Pydantic model class.
    requirements=None,                       # Optional ExtractionRequirements metadata.
    schema_dir=None,                         # Optional directory for saved schema files.
)
```

`extract()` options:

| Option | Type | Required | Description |
|--------|------|----------|-------------|
| `file_paths` | `list[str | Path]` | Yes | One or more PDF/image files. All files are sent together so the model can use cross-document context. |
| `user_requirements` | `str` | Yes | Natural-language description of the structured information to extract. |
| `extraction_model` | `type[BaseModel] | None` | No | Existing Pydantic model. If supplied with `requirements`, schema generation is skipped. |
| `requirements` | `ExtractionRequirements | CompositeExtractionRequirements | None` | No | Field metadata used for post-processing and normalization. Must match `extraction_model` when provided manually. |
| `schema_dir` | `str | Path | None` | No | Directory used to load/save generated schema files. If `schema_model.json` and `requirements.json` exist, they are reused. |

Schema resolution order:

1. If both `extraction_model` and `requirements` are provided, use them directly.
2. If `schema_dir` contains `schema_model.json` and `requirements.json`, rebuild the saved schema from them.
3. Otherwise, generate a schema from `user_requirements`, then save it to `schema_dir` if provided.

Supported input files:

```text
.pdf, .png, .jpg, .jpeg, .gif, .webp, .tiff, .tif, .bmp
```

---

## Result

`extract()` returns a `VisionExtractionResult`:

```python
result.data                 # Extracted structured data as a dict
result.verification         # Verification metadata, or None
result.usage                # UsageRecord with tokens, duration, and cost, or None
result.duration_s           # Wall-clock seconds for the extraction API call
result.model                # Model/deployment identifier used
result.documents_processed  # Number of input files
result.missing_required     # Required fields without a value, e.g. ["invoice_number", "items[1].price"]
```

### Missing required values

When the files lack a value that the schema requires, the rest of the answer is kept
and the missing value is left empty (`""`, `None` or `[]`, or the default stated in the
task). `missing_required` names the field, and a log warning does when the model gave no
valid value. With `include_verification=True` such a field has the lowest
`confidence_score`, 0.01, unless the model rated it.

The model is not asked again, since that would send every file once more. An answer that
is wrong in another way, such as a word where a number belongs or a value under a key the
schema does not have, raises a `ValidationError`.

When `include_verification=True`, scalar fields are returned with verification metadata:

```python
{
    "invoice_number": {
        "value": "INV-1001",
        "confidence_score": 0.98,
        "confidence_reason": "Value appears explicitly next to the invoice number label.",
        "found_in_text": True,
        "file": "invoice.pdf",
        "page": 1
    }
}
```

`confidence_score` and `confidence_reason` are the model rating its own answer in the
same call that extracted it. A misread value can still come back as 1.0, so do not
treat a high score as verified.

`found_in_text` is an independent check: the value is looked up in the PDF's text
layer, ignoring case, spacing, punctuation, thousands separators, the decimal separator
and the order of an ISO date. `file` is the name of the PDF it was found in and `page`
the 1-based page within that file: each file is numbered from its own first page.

| `found_in_text` | Meaning |
|---|---|
| `True` | The value is written on `page` of `file`. |
| `False` | A PDF text layer exists and the value is not on any page: a misread, or a value the model inferred or reworded (a category, a summary). Review these. |
| `None` | Not checked: images or scanned PDFs without a text layer, booleans and empty values. |

---

## Schema Generation

If no schema is supplied, `VisionExtractor` uses `SchemaGenerator` to build a dynamic Pydantic model from `user_requirements`.
With an explicit `api_config` from `get_llm_config(...)`, schema generation uses
the same provider and model as extraction. Without that shared config, legacy
schema generation follows `use_azure`: `True` uses Azure OpenAI and `False` uses
standard OpenAI configuration.

The generated schema supports:

- Flat objects: one record with scalar fields.
- Nested lists: repeated records/items/rows.
- Parent with nested list: one document-level object plus one repeated child collection.

Example parent-with-list output:

```python
{
    "date": "12-05-2026",
    "purchase_order_number": "4500001234",
    "supplier_number": "SUP-123",
    "contact": "Jane Smith",
    "line_items": [
        {
            "item_number": "10",
            "complete_description": "Copper wire",
            "quantity": 20,
            "price": "15.50",
            "material_number": "MAT-100"
        }
    ]
}
```

Schema persistence files:

```text
schema_model.json   # The model's classes and fields as data; this is what is loaded
requirements.json   # Field metadata and structure type
schema.py           # The same model as Python source, for reading only
```

Loading never imports `schema.py`; the model is rebuilt from
`schema_model.json` with `pydantic.create_model`. A folder saved by an older
gaik has only `schema.py` and `requirements.json`: a flat or
parent-with-children schema is rebuilt from `requirements.json` and
`schema_model.json` is written next to it, while a nested-list schema (whose
container field is recorded only in the model) raises `SavedSchemaError`, which
names the folder and how to convert it, rather than being generated again over
the saved one. Edits made by hand to `schema.py` have no effect.

Delete or change `schema_dir` when you want to force schema regeneration.

---

## Provider Examples

### OpenAI / Azure OpenAI

```python
extractor = VisionExtractor(
    model_provider="openai",
    model="gpt-6-luna",
    use_azure=False,
    reasoning_effort="low",
)
```

### Claude

```python
extractor = VisionExtractor(
    model_provider="claude",
    model="claude-sonnet-5-6",
    use_azure=False,
    reasoning_effort="high",
)
```

Claude uses tool calling for structured extraction. When thinking is enabled, forced tool use is not compatible with Claude's API, so the component uses automatic tool choice and raises an error if the extraction tool is not called.

### Google Gemini

```python
extractor = VisionExtractor(
    model_provider="google",
    model="gemini-3.1-pro-preview",
    vertex_ai=False,
    reasoning_effort="medium",
)
```

---

## Examples

See the runnable example script:

```text
implementation_layer/examples/software_components/vision_extractor/vision_extractor_example.py
implementation_layer/examples/software_components/vision_extractor/vision_extractor_example_minimal.py
```

The example demonstrates single-document and multi-document extraction, schema
persistence with `schema_model.json` and `requirements.json`, provider selection,
reasoning effort, table-merge instructions, verification, token usage, and cost
reporting.

---

## Usage And Cost

`result.usage` is a `UsageRecord`:

```python
result.usage.provider
result.usage.model
result.usage.input_tokens
result.usage.output_tokens
result.usage.thinking_tokens
result.usage.total_tokens
result.usage.duration_s
result.usage.cost_usd
```

Cost is calculated using shared pricing tables in `gaik.observability.pricing`. Reasoning/thinking tokens are billed at the output-token rate.

---

## When To Use This Component

Use `VisionExtractor` when:

- The original document layout is important for extraction.
- Tables have merged cells, split pages, or ambiguous headers.
- A text parser loses row alignment or document structure.
- You need one call to reason over multiple related files.
- You want structured output directly from the visual document.
- The task is high-value enough to justify a larger vision-model call.

Use the standard `extractor` when:

- You already have clean, reliable text or Markdown.
- Layout is simple and extraction does not depend on visual structure.
- You want a lower-cost two-step pipeline with reusable parsed text.

## License

MIT - see [LICENSE](../../../../../LICENSE)
