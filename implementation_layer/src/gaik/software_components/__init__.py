"""Building blocks namespace for gaik components.

Names only -- submodules are not imported here, so a missing optional
dependency never breaks ``import gaik.software_components``.
"""

__all__ = [
    "config",
    "input_limits",
    "file_type",
    "llm",
    "extractor",
    "schema_generator",
    "vision_extractor",
    "transcriber",
    "enhance_transcript",
    "text_to_speech",
    "parallel_transcriber",
    "parsers",
    "doc_classifier",
    "jev_classifier",
    "form_understander",
    "RAG",
    "postgres_agent",
    "tabular_agent",
    "evaluators",
    "validators",
    "source_normalizer",
    "knowledge_curator",
    "draft_reviewer",
    "report_synthesizer",
    "web_scraper",
    "web_research",
    "source_tracing",
    "source_material",
    "fields_to_docx",
]
