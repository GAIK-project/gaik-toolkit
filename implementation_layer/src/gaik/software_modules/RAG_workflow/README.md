# RAG Workflow

End-to-end RAG workflow:
parser -> embedder -> vector store -> retriever -> answer generator.

## Installation

```bash
pip install gaik[rag-workflow]        # parser="vision" (default): Docling + a vision model
pip install gaik[rag-workflow-text]   # parser="text": the text layer only, no Docling or torch
```

**Note:** Requires an embedding provider, a chat model, and Chroma for persistence, plus a vision model with the default parser. These stages can use different providers.

## Choosing the parser

| `parser` | Reads | Needs | Use when |
|---|---|---|---|
| `"vision"` (default) | PDFs, with Docling layout and a vision model describing images and figures | `gaik[rag-workflow]` (Docling, torch) and a vision-capable model | Scans, figures, diagrams or charts must be understood |
| `"text"` | The text layer of PDFs, and Word (.docx), text and Markdown files | `gaik[rag-workflow-text]` | Text-based documents; faster, cheaper and no model call while indexing |

`parser="text"` keeps the page number of each PDF chunk for citations and raises a
`ValueError` for a PDF without a text layer (a scan): use `parser="vision"` there.

---

## Choosing the reranker

`retriever_rerank=True` fetches four times `top_k` chunks and lets a cross-encoder choose
the best `top_k` of them. It is off by default, needs `sentence-transformers`
(`pip install gaik[retriever]`), downloads the model on first use and makes each question
slower.

The default model is trained on English. For questions in other languages, choose a
multilingual one (`retriever_rerank_model` needs a gaik release newer than 0.18.0):

```python
workflow = RAGWorkflow(
    retriever_rerank=True,
    retriever_rerank_model="cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
)
```

In the [RAG evaluation](../../../../../evaluation_layer/eval_methods/RAG_eval/README.md), a small test with documents in English, the
default model lost the right passage for 4 of 5 Finnish questions, while the multilingual
model found it for all of them. Test a reranker on your own questions before using it.

---

## Quick Start

```python
from gaik.software_modules.RAG_workflow import RAGWorkflow

workflow = RAGWorkflow()                 # or RAGWorkflow(parser="text")
workflow.index_documents(["document.pdf"])

result = workflow.ask("What is the total amount?", stream=False)
print(result.answer)
```

---

## Features

- **Vision Parsing** - Extracts text and image descriptions (default)
- **Text Parsing** - `parser="text"` reads the text layer without Docling or a vision model
- **Persistent Vector Store** - Chroma-backed storage
- **Re-ranked Retrieval** - Optional cross-encoder reranking, with a model you choose
  (see [Choosing the reranker](#choosing-the-reranker))
- **Citations** - Optional; numbered references are resolved to the retrieved chunks,
  and `RAGWorkflowResult.citations` holds only retrieved chunks. A source written in
  another form is left as written (see the
  [Answer Generator README](../../software_components/RAG/answer_generator/README.md#citations))
- **Conversation History** - Last-n Q/A memory
- **Retrieved Text as Data** - Each chunk reaches the answer model in its own
  labelled block, apart from the instructions and the question (see the
  [Answer Generator README](../../software_components/RAG/answer_generator/README.md))

---

## Basic API

### RAGWorkflow

```python
workflow = RAGWorkflow(
    api_config: dict | None = None,
    use_azure: bool = True,
    parser: Literal["vision", "text"] = "vision",
    parser_config: dict | None = None,
    embedding_config: dict | None = None,
    answer_config: dict | None = None,
    persist: bool = True,
    persist_path: str = "chroma_store",
    collection_name: str = "gaik_rag",
    owner: str | None = None,
    embedding_model: str | None = None,
    retriever_top_k: int = 5,
    retriever_threshold: float | None = None,
    retriever_hybrid: bool = False,
    retriever_rerank: bool = False,
    retriever_rerank_model: str | None = None,
    citations: bool = True,
    stream: bool = True,
    conversation_history: bool = True,
    last_n: int = 3,
)
```

### Methods

```python
index_result = workflow.index_documents(
    file_paths: Iterable[str | Path],
    filenames: list[str] | None = None,
    document_ids: list[str | int] | None = None,
)
# Each file is one document, identified by its entry in document_ids or else its
# path as given, with forward slashes (Path(path).as_posix()); filenames are display
# names only, so two files with the same name are two documents. Indexing a document
# again replaces its chunks. Files saved under a new temporary path each time need
# document_ids to be replaced.
# The path is not resolved: "data/a.pdf" and its absolute path are two documents,
# and one relative path indexed from two working directories is one. Pass paths
# spelled the same way each time, or document_ids. Every id is checked before the
# first file is parsed.

deleted = workflow.delete_document(document_id: str | int)  # chunks deleted
# A persisted collection from an earlier gaik release still answers, but its
# chunks are not replaced or deleted this way: index into a new collection_name.

result = workflow.ask(
    query: str,
    top_k: int | None = None,
    score_threshold: float | None = None,
    filters: dict | None = None,
    include_scores: bool = False,
    stream: bool | None = None,
)
```

### Several users

- `owner` (a user or session id) records the indexed documents for that owner, and
  `ask()` retrieves only that owner's documents, also from a collection and folder that
  other owners share. Without it, every workflow on the same collection reads every
  document in it.
- The conversation history (`conversation_history`, `last_n`) is kept on the workflow
  object. A service with several users creates one workflow per user or session; a shared
  one would put one user's earlier questions in another user's prompt.

---

## Configuration

Use `get_llm_config` to select separate providers for each stage. Omitted stage configs use the shared `api_config`; the legacy `use_azure` default still works. When all three stage configs are explicit, no default Azure/OpenAI credentials are loaded.

```python
from gaik.software_components.llm import get_llm_config

workflow = RAGWorkflow(
    parser_config=get_llm_config("openai", model="gpt-6-luna"),
    embedding_config=get_llm_config("google", embedding_model="gemini-embedding-001"),
    answer_config=get_llm_config("aitta"),
)
```

Choose a vision-capable model for parsing and a service-supported embedding model. Anthropic has no native embedding API; Aitta and custom compatible servers require an explicit embedding model from their catalog.

---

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

See [examples/RAG/](../../../../examples/RAG/) for usage:
- `rag_workflow_chat.py` - Interactive conversation loop

---

## Resources

- **Repository**: [github.com/GAIK-project/gaik-toolkit](https://github.com/GAIK-project/gaik-toolkit)
- **Examples**: [implementation_layer/examples/software_components/](https://github.com/GAIK-project/gaik-toolkit/tree/main/implementation_layer/examples/software_components)
- **Contributing**: [CONTRIBUTING.md](../../../../CONTRIBUTING.md)
- **Issues**: [github.com/GAIK-project/gaik-toolkit/issues](https://github.com/GAIK-project/gaik-toolkit/issues)

## License

MIT - see [LICENSE](../../../../LICENSE)
