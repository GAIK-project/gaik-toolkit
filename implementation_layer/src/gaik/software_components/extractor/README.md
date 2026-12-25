# Extractor

Extract structured data from documents using natural language requirements with automatic Pydantic schema generation.

## Installation

```bash
pip install "gaik[extract]"
```

**Note:** Works with any provider configured with `get_llm_config()` (OpenAI, Azure
OpenAI, Google, Anthropic, CSC Aitta, other OpenAI-compatible servers or optional
LiteLLM) when the model supports structured output. See the
[multi-provider guide](https://gaik-project.github.io/gaik-toolkit/toolkit/multi-provider-llm/).

---

## Quick Start

```python
from gaik.software_components.extractor import SchemaGenerator, DataExtractor, get_openai_config

# Configure
config = get_openai_config(use_azure=True)

# Use settings compatible with models that support reasoning effort.
MODEL = 'gpt-5.6-sol'
MODEL_OPTIONS = {
    'temperature': None,  # Omit temperature from the API request
    'reasoning_effort': 'low',
}

# Generate schema from natural language
generator = SchemaGenerator(config=config, model=MODEL, **MODEL_OPTIONS)
schema = generator.generate_schema(
    user_requirements="Extract: project title (string), budget (decimal), status (enum: active, completed)"
)

# Extract data
extractor = DataExtractor(config=config, model=MODEL, **MODEL_OPTIONS)
results = extractor.extract(
    extraction_model=schema,
    requirements=generator.item_requirements,
    user_requirements="Extract project info",
    documents=["Project: AI Initiative, Budget: EUR2.5M, Status: Active"]
)

print(results)  # [{'project_title': 'AI Initiative', 'budget': 2500000.0, 'status': 'active'}]
```

---

## Features

- **Natural Language -> Schema** - Describe extraction needs in plain English, get Pydantic models
- **Auto Structure Detection** - Automatically detects flat vs nested data patterns
- **Type-Safe Extraction** - Full Pydantic validation with field types, enums, and patterns
- **Multi-Provider** - OpenAI, Azure OpenAI, Google, Anthropic, Aitta and other OpenAI-compatible servers
- **JSON Export** - Save results to JSON files automatically

---

## Basic API

### SchemaGenerator

```python
from gaik.software_components.extractor import SchemaGenerator

generator = SchemaGenerator(
    config: dict,                         # get_llm_config() or get_openai_config()
    model: str | None = None,             # Optional model override
    temperature: float | None = 0.0,      # None omits the parameter
    reasoning_effort: str | None = None,  # e.g. low, medium, or high
)

# Generate schema
schema = generator.generate_schema(user_requirements: str)

# Access components
generator.extraction_model      # Generated Pydantic model
generator.item_requirements     # Field specifications
generator.structure_analysis    # Structure type analysis

# Regenerate over an approved schema and see what changed before saving it
result = generator.generate_schema_with_usage(
    user_requirements, approved_requirements=approved, approved_structure="flat"
)
print(result.diff)              # SchemaDiff; also compare_requirements(approved, new)
```

See the [schema generator README](../schema_generator/README.md#review-a-new-schema-against-the-approved-one).

### DataExtractor

```python
from gaik.software_components.extractor import DataExtractor

extractor = DataExtractor(
    config: dict,                         # get_llm_config() or get_openai_config()
    model: str | None = None,             # Optional model override
    temperature: float | None = 0.0,      # None omits the parameter
    reasoning_effort: str | None = None,  # e.g. low, medium, or high
    strict: bool = False,                 # True raises when a required value is missing
)

# Extract data
results = extractor.extract(
    extraction_model=schema,
    requirements=field_specs,
    user_requirements=requirements_text,
    documents=["doc1", "doc2"],
    save_json=True,            # Optional
    json_path="results.json"   # Optional
)
```

### Missing required values

A document often lacks a value that the schema requires. By default this does not
stop the run: the model is asked once more, then the rest of its answer is kept, the
missing value is left empty (`""`, `None` or `[]`, or the default stated in the task),
and the next documents are extracted as usual. A log warning names the fields, never
their contents.

`extract_with_usage()` also lists the required fields without a value, per document:

```python
result = extractor.extract_with_usage(
    extraction_model=schema,
    requirements=field_specs,
    user_requirements=requirements_text,
    documents=["doc1", "doc2"],
)
for record, missing in zip(result.data, result.missing_required):
    if missing:
        print("Check by hand:", missing)   # e.g. ["invoice_number", "items[1].price"]
```

`DataExtractor(config, strict=True)` raises pydantic's `ValidationError` instead, when an
answer still fails the schema after the second try. An answer that is wrong in another
way, such as a word where a number belongs or a value under a key the schema does not
have, raises in both modes.

In your own Pydantic models, avoid rules that forbid an empty value (`min_length=1`, a
date `pattern`): a model that must follow such a rule may invent a value to satisfy it.
Allow the empty value and check `missing_required` instead.

### How Schema Artifacts Are Used

The schema generator produces two complementary artifacts. They overlap in
some field metadata, but serve different runtime purposes:

| Artifact | Main purpose | When used |
|----------|--------------|-----------|
| Generated Pydantic model (`.py`) | Defines the structured-output contract: field names, types, nesting, enums, defaults, descriptions, and whether extra fields are forbidden. | During the LLM call and initial response parsing. |
| `requirements.json` | Preserves field policies such as required-key behavior, nullability, explicit defaults, enum values, formats, and list metadata. | After parsing, for deterministic field-policy processing and normalization. |

```mermaid
flowchart TD
    A["Document + extraction prompt"] --> C["One LLM structured-output call"]
    B["Generated Pydantic model (.py)"] --> C
    C --> D["Parsed Pydantic object"]
    D --> E["model_dump()"]
    E --> G["Field-policy processing"]
    F["requirements.json<br/>loaded as requirements object"] --> G
    G --> H["Date and list normalization"]
    H --> I["Final extraction result"]

    classDef input fill:#e6f3ff,stroke:#7ab8e6,color:#003b66,stroke-width:1px;
    classDef process fill:#eef7ff,stroke:#91b9d6,color:#003b66,stroke-width:1px;
    classDef output fill:#e8f7ef,stroke:#79bd98,color:#174d30,stroke-width:1px;
    class A,B,F input;
    class C,D,E,G,H process;
    class I output;
```

For each document, `DataExtractor` sends the original extraction requirements
and document text in one extraction request, with the Pydantic model as the
structured response format. The model constrains the response shape, while its
field descriptions also provide semantic guidance. A format mentioned only in
a description guides the LLM; strict rejection requires that constraint to be
encoded in the Pydantic type, pattern, or validator.

The provider response is parsed and validated against the Pydantic model before
post-processing. If only required values are missing, the rest of the answer goes on
(see [Missing required values](#missing-required-values)); any other failure raises.
Then `model_dump()` produces a dictionary and the loaded
requirements are applied locally:

- `apply_field_policies()` fills required keys and handles nullability,
  explicit defaults, invalid enum values, and type-appropriate fallbacks.
- `normalize_extracted_data()` normalizes supported values, including requested
  date formats and scalar lists.

This post-processing does not make another LLM call. It generally repairs or
standardizes values rather than raising validation errors. It also does not
verify that a valid-looking value is factually supported by the source; that
requires a separate grounding or evidence-validation stage.

Field names are keys in lowercase ASCII snake_case: `field_key()` turns
`toimituspäivämäärä` into `toimituspaivamaara`, `Größe` into `grosse` and
`dueDate` into `due_date`, and leaves `iPhone`, `pH`, `MHz` and `GmbH` one
word. Two names with one key (`sää` and `saa`) are refused as duplicates; use
`field_key()` to check names first or to map output keys back to your own
names. Keys Pydantic reserves (`model_dump`, `model_validate`, `model_config`)
are refused as well.

A date field gets the output format written in its own line or clause of the
task, then a format the task gives for all dates. A task-level rule to keep
dates as written ("Preserve original wording, dimensions, dates, and labels",
"Keep all dates as written", "Säilytä päivämäärät sellaisinaan") keeps the other
date fields as text. The rule is read conservatively: where a sentence is unclear,
dates are handled as without it. It is not applied when it describes the source
("Suppliers write dates as text"), is scoped to one field or part of the document
("Keep dates as written in the notes", "For shipments only, ...", or under a
"## Line items" heading, since the parent's fields would get it too), or when the
task asks anywhere for dates in a format ("Otherwise normalize dates to ISO 8601").

### Configuration

```python
from gaik.software_components.extractor import get_openai_config
from gaik.software_components.llm import get_llm_config

# Azure OpenAI (default)
config = get_openai_config(use_azure=True)

# Standard OpenAI
config = get_openai_config(use_azure=False)

# Any supported provider, e.g. CSC Aitta or Google
config = get_llm_config("aitta")
```

### Sampling and reasoning compatibility

For reasoning models, pass an active `reasoning_effort` and set
`temperature=None`. This omits `temperature` from the API request instead of
sending JSON `null`. Use the same options for `SchemaGenerator` and
`DataExtractor`:

```python
MODEL = 'gpt-5.6-sol'
MODEL_OPTIONS = {
    'temperature': None,
    'reasoning_effort': 'low',
}

generator = SchemaGenerator(config=config, model=MODEL, **MODEL_OPTIONS)
extractor = DataExtractor(config=config, model=MODEL, **MODEL_OPTIONS)
```

Do not combine an active reasoning effort (`low`, `medium`, or `high`) with
a custom temperature. Supported reasoning-effort values are model-specific;
check the selected model's OpenAI documentation.

With its defaults (`temperature=0.0`, no `reasoning_effort`), `SchemaGenerator`
sends GPT-6 Sol/Luna and GPT-5.6 `reasoning_effort="none"` in its requirements
parses, so their temperature applies; with reasoning and free sampling these
models sometimes kept only the first field of a task. Its structure detection and
`DataExtractor` send no effort unless you set one.

---

### Source material as data

`DataExtractor` sends each document as material, apart from the task: the
system message holds the extraction rules and the sentence in
`SOURCE_MATERIAL_INSTRUCTION`, and the user message holds your
`user_requirements` and the document inside a `<source_material>` block with a
random id for each call ([`gaik.software_components.source_material`](../source_material.py)). A sentence in the document cannot close
the block or change the task, the schema or the rules. The call, the schema and
the return value are unchanged.

To check that the values are written in the document, run the extraction
through [Source Tracing](../source_tracing/README.md) (`augment`, then
`check_text`): it compares each value with a quote from the source and needs no
model call.

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `AZURE_API_KEY` | Azure only | Azure OpenAI API key |
| `AZURE_ENDPOINT` | Azure only | Azure OpenAI endpoint URL |
| `AZURE_DEPLOYMENT` | Azure only | Azure deployment name |
| `OPENAI_API_KEY` | OpenAI only | Standard OpenAI API key |
| `AZURE_API_VERSION` | Optional | API version (default: 2025-03-01-preview) |

---

## Examples

See [implementation_layer/examples/software_components/extractor/](../../../../examples/software_components/extractor/) for complete examples:
- `extraction_example_1.py` - Basic extraction
- `extraction_example_2.py` - Nested/hierarchical extraction
- `extraction_example_3.py` - Manual schema definition
- `extraction_example_4.py` - Schema persistence

---

## Resources

- **Repository**: [github.com/GAIK-project/gaik-toolkit](https://github.com/GAIK-project/gaik-toolkit)
- **Examples**: [implementation_layer/examples/software_components/extractor/](https://github.com/GAIK-project/gaik-toolkit/tree/main/implementation_layer/examples/software_components/extractor)
- **Contributing**: [CONTRIBUTING.md](../../../../../guidance_layer/CONTRIBUTING.md)
- **Issues**: [github.com/GAIK-project/gaik-toolkit/issues](https://github.com/GAIK-project/gaik-toolkit/issues)

## License

MIT - see [LICENSE](../../../../../LICENSE)

