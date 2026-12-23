# Documents to Structured Data (Software Component)

Parse documents (PDF/images/DOCX) with a selectable parser, then extract structured data.

- Import: `from gaik.software_modules.documents_to_structured_data import DocumentsToStructuredData`
- Example: `examples/software_components/documents_to_structured_data/pipeline_example.py`
- Outputs: parsed text, extracted fields, and the generated schema + requirements.
- Schema reuse: see `generate_schema` / `schema_name` flags in the example; schemas are persisted under `schema/`.

## Basic Usage

```python
from gaik.software_modules.documents_to_structured_data import DocumentsToStructuredData

pipeline = DocumentsToStructuredData(use_azure=True)
result = pipeline.run(
    file_path="sample.pdf",
    user_requirements="""
    Extract invoice number, sender, receiver, PO number, date, subtotal, discount, tax
    """,
    parser_choice="vision_parser",   # vision_parser | docling | pymupdf | docx
    parser_ctor={},
    parse_options={},
    extractor_ctor={},               # e.g., {"model": "gpt-6-luna"}
    extract_options={"save_json": False},
)

print(result.parsed_documents[0])
print(result.extracted_fields)
```

## Parameters

### Constructor
- `api_config`: Shared default config. If a stage needs a fallback and this is omitted, `get_openai_config(use_azure)` is used. No default credentials are loaded when both stage configs are explicit.
- `use_azure`: Boolean, passed to `get_openai_config` when `api_config` is not supplied.
- `parser_config`: Optional separate provider config for the vision parser.
- `extraction_config`: Optional separate provider config for schema generation and text extraction. Omitted stage configs use `api_config`.

```python
from gaik.software_components.llm import get_llm_config

pipeline = DocumentsToStructuredData(
    parser_config=get_llm_config("openai", model="gpt-6-luna"),
    extraction_config=get_llm_config("aitta"),
)
```

The configured parsing model must support image input. Text extraction can use any configured provider that supports structured output. Local parsers (`pymupdf`, `docling`, `docx`) do not use `parser_config`.

### `run(...)`
- `file_path`: Path to the document to parse (PDF/image/DOCX).
- `user_requirements`: Natural-language description of fields to extract.
- `parser_choice`: `vision_parser`, `docling`, `pymupdf`, or `docx`.
- `parser_ctor`: Dict passed to the chosen parser constructor (e.g., `custom_prompt` for VisionParser, `enable_ocr` for Docling).
- `parse_options`: Dict passed to the parser's read call (e.g., `dpi` or `clean_output` for VisionParser's `convert_pdf`, `use_markdown` for the others).
- `extractor_ctor`: Dict passed to `DataExtractor(...)` (e.g., `model` override, applied to schema gen and extraction).
- `extract_options`: Dict passed to `DataExtractor.extract(...)` (e.g., `save_json`, `json_path`). The example also uses:
  - `generate_schema` (bool): If `True`, generate a new schema; if `False`, try to load from disk via `load_schema`.
  - `schema_name` (str): Base filename (no `.py`) for saving/loading schema; defaults to `schema`.
- `schema`: Optional pre-generated schema model to reuse.
- `requirements`: Optional `ExtractionRequirements` matching the schema.
- Every name in these dicts must be a parameter of the component it goes to, and stage configs (`config`, `api_config`, `openai_config`) are refused: pass them to the constructor (`api_config`, `parser_config`, `extraction_config`). A `ValueError` names the option before anything is parsed.

### Returns (`PipelineResult`)
- `parsed_documents`: List of parsed text strings.
- `extracted_fields`: List of dicts returned by the extractor.
- `schema`: Generated or provided schema model.
- `requirements`: Corresponding `ExtractionRequirements`.

## Schema Persistence (example pattern)
- To reuse a schema, set `generate_schema=False` and `schema_name` to the desired base name; ensure `<name>_model.json` and `<name>_requirements.json` exist under `schema/`. `load_schema` rebuilds the model from `<name>_model.json` as data and never imports `<name>.py`, which is written only for reading. A folder from an older gaik without `<name>_model.json` is rebuilt from the requirements for a flat or parent-with-children schema; for a nested-list schema `load_schema` raises `SavedSchemaError`, naming the folder and how to convert it, instead of generating a new schema over the saved one. When a model cannot be saved as data, `save_schema` removes an older `<name>_model.json`, so the load rebuilds from the new requirements.
- To generate and save a schema, set `generate_schema=True`; the example uses `pipeline.save_schema(...)` to write both artifacts to `schema/`.
