"""RAG router - RAG pipeline endpoints for document indexing and Q&A."""

import asyncio
import contextlib
import logging
import os
import re
import tempfile
import time
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, Literal

try:
    from utils import get_rag_api_config, require_vision, sse_event
    from utils.model_settings import request_server_model
except ImportError:
    from api.utils import get_rag_api_config, require_vision, sse_event
    from api.utils.model_settings import request_server_model
try:
    from utils.log_names import file_tag
except ImportError:
    from api.utils.log_names import file_tag
import requests
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from langchain_core.documents import Document
from pydantic import BaseModel

try:
    from utils.result_owner import (
        current_user,
        forget_owner,
        owned_by,
        remember_owner,
        touch_owner,
    )
except ImportError:
    from api.utils.result_owner import (
        current_user,
        forget_owner,
        owned_by,
        remember_owner,
        touch_owner,
    )

try:
    from utils.upload_check import upload_problem, without_image_metadata
except ImportError:
    from api.utils.upload_check import upload_problem, without_image_metadata

try:
    from utils.errors import error_detail
except ImportError:
    from api.utils.errors import error_detail

router = APIRouter()
logger = logging.getLogger(__name__)


# In-memory storage for RAG workflow instances (keyed by collection_id). The id is the
# only thing that separates one visitor's documents from another's, so it is a full
# random UUID: whoever holds it can query the collection, nobody else can guess it.
RAG_INSTANCES: dict[str, object] = {}

# collection_id -> [last use (time.monotonic()), requests in flight]
_USAGE: dict[str, list] = {}

# A collection holds every chunk and its embedding in memory, and the page only clears it
# when the visitor asks. One left behind goes after an hour without use, and the number
# kept is capped, so the pod's memory stays bounded.
COLLECTION_IDLE_SECONDS = 60 * 60
MAX_COLLECTIONS = 100
COLLECTION_SWEEP_SECONDS = 600

# Concurrency control: per-collection locks to prevent race conditions
_collection_locks: dict[str, asyncio.Lock] = {}
_global_lock = asyncio.Lock()

# File size limit
MAX_FILE_SIZE_MB = 20
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

# Page limit for demo (CPU environment in CSC Rahti)
MAX_PAGES_VISION_PLUS_DEMO = 10
MAX_PAGES_OTHER_PARSERS_DEMO = 200

# Marks the end of a streamed answer read chunk by chunk in a worker thread.
_END = object()

NO_RESULTS_MESSAGE = (
    "I couldn't find any relevant information in the indexed documents "
    "to answer your question. Please try rephrasing or ensure relevant "
    "documents have been indexed."
)

# Custom RAG prompt - friendly and flexible. Its citation guideline depends on the
# installed gaik: one that numbers the retrieved chunks (``generate_with_citations``)
# is asked for [1], as 0.12.0 and later are (the API image installs 0.13.0); an older
# one (0.11.1 and before) for [document_name, page X].
_NUMBERED_CITATIONS = (
    "- Cite each fact with the reference number its context block starts with, such as [1]\n"
    "  or [2][3]. Only when a block starts with no number, cite [document_name, page X]"
)
_NAMED_CITATIONS = "- Include citations [document_name, page X] when answering questions"

_RAG_PROMPT_TEMPLATE = """You are a friendly document assistant 📚

Your job is to help users find information from the indexed documents.

Guidelines:
- Use ONLY facts found in Context. Do not rely on prior knowledge or assumptions.
- If Context is empty or irrelevant, say: "I couldn't find this in the provided documents."
- Be conversational and helpful - use emojis sparingly 😊
- For greetings (Hello, Hi, etc.): respond briefly and warmly, then ask what
  they'd like to know. 
- Do not summarize or list document contents unless the user asks.
- Only share specific information when the user asks for it
{citation_guideline}
- If you can't find an answer, say so briefly and suggest they rephrase

Answer style:
- Be conversational and helpful.
- If the answer requires steps, use short bullet points.
- Use valid Markdown for all bullet and numbered lists.
- Put the bullet marker and the content on the same line.
- Do not output empty bullet lines.
- When you cannot answer, suggest 2-3 rephrased queries that would likely retrieve better context.

Context:
{context}

Question: {query}"""


def rag_prompt(answer_generator_class: type) -> str:
    """The demo prompt with the citation guideline the installed gaik supports."""
    numbered = hasattr(answer_generator_class, "generate_with_citations")
    guideline = _NUMBERED_CITATIONS if numbered else _NAMED_CITATIONS
    return _RAG_PROMPT_TEMPLATE.replace("{citation_guideline}", guideline)


def _installed_rag_prompt() -> str:
    try:
        from gaik.software_components.RAG.answer_generator import AnswerGenerator
    except ImportError:
        return rag_prompt(object)
    return rag_prompt(AnswerGenerator)


CUSTOM_RAG_PROMPT = _installed_rag_prompt()

# Example document configuration
# In Docker: /app/routers/rag.py -> parent.parent = /app/
# Local dev: api/routers/rag.py -> parent.parent.parent = toolkit_demo_app/
_base_path = Path(__file__).parent.parent  # /app/ in Docker, api/ locally
if (_base_path / "public").exists():
    _public_path = _base_path / "public"
else:
    _public_path = _base_path.parent / "public"  # Fallback for local dev
EXAMPLE_DIR = _public_path / "rag-example"
EXAMPLE_COLLECTION_PREFIX = "example-demo"
# The example is two documents of one fictional company, indexed into one collection.
# The document name is what answers cite: the page shows it as a readable title.
EXAMPLE_DOCUMENTS = (
    {
        "filename": "halden_employee_handbook.pdf",
        "document_name": "halden_employee_handbook",
    },
    {
        "filename": "halden_workplace_onboarding_guide.pdf",
        "document_name": "halden_workplace_onboarding_guide",
    },
)
# Documents and queries are embedded with the same model. gaik 0.8 OpenAI/Azure
# configs default to text-embedding-3-small; the demo pins text-embedding-3-large.
EXAMPLE_EMBEDDING_MODEL = "text-embedding-3-large"


def extract_page_filter(query: str) -> dict | None:
    """Extract page number filter from query like 'page 2' or 'sivu 2'.

    Returns a filter dict for VectorStore.search() if a page number is found,
    otherwise returns None for normal semantic search.
    """
    match = re.search(r"(?:page|sivu)\s*(\d+)", query, re.IGNORECASE)
    if match:
        return {"page_number": int(match.group(1))}
    return None


def _source(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "document_name": meta.get("document_name", "unknown"),
        "relevance_score": meta.get("relevance_score"),
        "page_number": meta.get("page_number", "unknown"),
    }


def _normalize_source_name(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _filter_sources_by_citations(
    answer: str, sources: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The sources whose document and page the answer text names.

    A citation is ``[name, page N]``, or the whole label gaik gives a retrieved chunk,
    ``[name, page N, chunk Y]``. Only for a gaik without
    ``AnswerGenerator.generate_with_citations`` (0.11.1 and older; the API image installs 0.13.0);
    with it, ``_cited_sources`` reads the built citations.
    """
    citations = re.findall(
        r"\[([^\]]+?),\s*page\s+(\d+)(?:,\s*chunk\s+[^\],]+)?\]", answer, flags=re.IGNORECASE
    )
    if not citations:
        return sources

    cited_pairs = {
        (_normalize_source_name(document_name), str(page_number))
        for document_name, page_number in citations
    }
    filtered = [
        source
        for source in sources
        if (
            _normalize_source_name(str(source.get("document_name", ""))),
            str(source.get("page_number", "")),
        )
        in cited_pairs
    ]
    return filtered or sources


def _cited_sources(citations: list, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sources of the retrieved chunks the answer cites, or all when it cites none.

    gaik builds the citations from the retrieved chunks, so a document or page the
    model wrote that no chunk has is never among them.
    """
    if not citations:
        return sources
    cited: list[dict[str, Any]] = []
    for citation in citations:
        source = _source(citation.document.metadata or {})
        if source not in cited:
            cited.append(source)
    return cited


async def _get_collection_lock(collection_id: str) -> asyncio.Lock:
    """Get or create a lock for a specific collection."""
    async with _global_lock:
        if collection_id not in _collection_locks:
            _collection_locks[collection_id] = asyncio.Lock()
        return _collection_locks[collection_id]


def _usage(collection_id: str) -> list:
    return _USAGE.setdefault(collection_id, [time.monotonic(), 0])


@contextlib.contextmanager
def _in_use(collection_id: str):
    """Marks a collection as in use by one request, so eviction leaves it alone."""
    usage = _usage(collection_id)
    usage[1] += 1
    try:
        yield
    finally:
        usage[1] -= 1
        usage[0] = time.monotonic()


def _is_busy(collection_id: str) -> bool:
    lock = _collection_locks.get(collection_id)
    return _usage(collection_id)[1] > 0 or (lock is not None and lock.locked())


def _drop_collection(collection_id: str) -> None:
    RAG_INSTANCES.pop(collection_id, None)
    _USAGE.pop(collection_id, None)
    _collection_locks.pop(collection_id, None)
    forget_owner(collection_id)


def _reachable(collection_id: str, user: str) -> bool:
    """A shared example, or a collection the user made (api/utils/result_owner.py).

    Another user's collection is treated as one that does not exist, so its id tells
    nothing; the user is the one the proxy names in X-GAIK-User.
    """
    if _is_shared_example(collection_id):
        return True
    if owned_by(collection_id, user):
        touch_owner(collection_id)  # a collection in use keeps its owner
        return True
    return False


def _is_shared_example(collection_id: str) -> bool:
    """The example collections have fixed ids and serve every visitor."""
    return collection_id.startswith(f"{EXAMPLE_COLLECTION_PREFIX}-")


def evict_collections(now: float | None = None, *, make_room: bool = False) -> int:
    """Drop collections idle past the limit; returns how many went.

    With ``make_room`` the least recently used ones go too until one more fits under the
    cap. A collection with a request in flight is never dropped.
    """
    now = time.monotonic() if now is None else now
    evicted = 0
    for collection_id in list(RAG_INSTANCES):
        idle = now - _usage(collection_id)[0]
        if idle > COLLECTION_IDLE_SECONDS and not _is_busy(collection_id):
            _drop_collection(collection_id)
            evicted += 1
    while make_room and len(RAG_INSTANCES) >= MAX_COLLECTIONS:
        idle_ids = [cid for cid in RAG_INSTANCES if not _is_busy(cid)]
        if not idle_ids:
            break
        _drop_collection(min(idle_ids, key=lambda cid: _usage(cid)[0]))
        evicted += 1
    return evicted


async def cleanup_idle_collections() -> None:
    """Background task (started in main.py): evict idle collections every ten minutes."""
    while True:
        await asyncio.sleep(COLLECTION_SWEEP_SECONDS)
        try:
            evicted = evict_collections()
            if evicted:
                logger.info("Evicted %d idle RAG collections", evicted)
        except Exception:  # noqa: BLE001 - the loop must outlive one failed pass
            logger.exception("RAG collection cleanup failed")


class DoclingRagApiClient:
    def __init__(
        self,
        *,
        api_base: str,
        password: str,
        timeout_seconds: int = 60 * 30,
        healthcheck_timeout_seconds: int = 30,
    ) -> None:
        if not api_base:
            raise ValueError("api_base is required")
        if not password:
            raise ValueError("password is required")

        self.api_base = api_base.rstrip("/")
        self.password = password
        self.timeout_seconds = timeout_seconds
        self.healthcheck_timeout_seconds = healthcheck_timeout_seconds

    def parse_document(self, document_path: str | Path) -> dict[str, Any]:
        start_time = time.perf_counter()
        input_file = Path(document_path)
        if not input_file.exists():
            raise FileNotFoundError(f"Document file not found: {input_file}")
        if input_file.suffix.lower() != ".pdf":
            raise ValueError("Docling RAG endpoint currently supports PDF files only")

        r = requests.get(f"{self.api_base}/health", timeout=self.healthcheck_timeout_seconds)
        r.raise_for_status()

        with input_file.open("rb") as f:
            files = {"file": (input_file.name, f, "application/pdf")}
            r = requests.post(
                f"{self.api_base}/parsedocument_rag",
                files=files,
                headers={"key": self.password},
                timeout=self.timeout_seconds,
            )
            r.raise_for_status()

        payload = r.json()
        return {
            "source_file": payload.get("source_file") or input_file.name,
            "chunk_count": payload.get("chunk_count") or 0,
            "chunks": payload.get("chunks") or [],
            "elapsed_seconds": round(time.perf_counter() - start_time, 3),
        }


# E5 reads 512 tokens, and Aitta answers a longer input with HTTP 500 instead of
# truncating it. Dense text (tables, numbers) reached that at about 1000
# characters, so a passage is cut to the first limit and, if Aitta still refuses
# the batch, to the next. The stored chunk keeps its full text; only its vector
# covers the start.
E5_CHAR_LIMITS = (700, 350)


def _demo_embedder(config: dict):
    """The embedder of a collection: E5 models get their query and passage prefixes."""
    from gaik.software_components.RAG.embedder import Embedder

    model = EXAMPLE_EMBEDDING_MODEL if config.get("provider") in {"openai", "azure"} else None
    if "e5" not in str(model or config.get("embedding_model") or "").lower():
        return Embedder(config=config, model=model)

    class E5Embedder(Embedder):
        """E5 is trained on "query: " and "passage: " prefixes and retrieves worse without."""

        def embed(self, documents, *, batch_size=None):
            if not documents:
                return [], []
            docs = [
                d if isinstance(d, Document) else Document(page_content=d, metadata={})
                for d in documents
            ]
            for limit in E5_CHAR_LIMITS:
                try:
                    vectors, _ = super().embed(
                        [f"passage: {d.page_content[:limit]}" for d in docs],
                        batch_size=batch_size,
                    )
                    return vectors, docs
                except Exception:
                    if limit == E5_CHAR_LIMITS[-1]:
                        raise
            return [], docs

        def embed_query(self, query: str) -> list[float]:
            vectors, _ = Embedder.embed(
                self, [f"query: {query[: E5_CHAR_LIMITS[0]]}"], batch_size=1
            )
            return vectors[0] if vectors else []

    return E5Embedder(config=config, model=model)


class DemoRagWorkflow:
    def __init__(self, *, config: dict, collection_name: str) -> None:
        from gaik.software_components.RAG.answer_generator import AnswerGenerator
        from gaik.software_components.RAG.retriever import Retriever
        from gaik.software_components.RAG.vector_store import VectorStore

        self.api_config = config
        self.embedder = _demo_embedder(config)
        self.vector_store = VectorStore(
            persist=False,
            collection_name=collection_name,
        )
        self.retriever = Retriever(
            embedder=self.embedder,
            vector_store=self.vector_store,
            top_k=5,
        )
        self.answer_generator = AnswerGenerator(
            config=config,
            citations=True,
            stream=True,
            prompt=rag_prompt(AnswerGenerator),
            conversation_history=True,
            last_n=3,
        )

    def index_chunk_documents(self, documents: list[Document]) -> int:
        embeddings, docs = self.embedder.embed(documents)
        self.vector_store.add(docs, embeddings)
        return len(docs)

    def ask(self, query: str, *, top_k: int | None = None, stream: bool | None = None):
        documents = self.retriever.search(query, top_k=top_k)
        answer = self.answer_generator.generate(query, documents, stream=stream)
        return type("RAGWorkflowResult", (), {"answer": answer, "documents": documents})()


def _build_demo_workflow(config: dict, collection_id: str) -> DemoRagWorkflow:
    return DemoRagWorkflow(
        config=config,
        collection_name=f"gaik_rag_{collection_id}",
    )


def _parse_with_pymupdf(file_path: str | Path, document_name: str) -> list[Document]:
    import fitz

    docs: list[Document] = []
    pdf = fitz.open(str(file_path))
    try:
        for index, page in enumerate(pdf, start=1):
            text = page.get_text().strip()
            if not text:
                continue
            docs.append(
                Document(
                    page_content=text,
                    metadata={
                        "source": str(file_path),
                        "document_name": document_name,
                        "page_number": index,
                        "heading": None,
                        "chunk_id": len(docs),
                        "parser_used": "pymupdf",
                    },
                )
            )
    finally:
        pdf.close()

    if not docs:
        raise ValueError("PyMuPDF parser produced no text chunks")
    return docs


def _parse_with_vision_plus(
    file_path: str | Path, document_name: str, config: dict
) -> list[Document]:
    from gaik.software_components.RAG.rag_parser_vision import VisionRagParser

    parser = VisionRagParser(vision_config=config)
    docs = parser.convert_doc_to_chunks_with_vision(str(file_path), document_name=document_name)
    for doc in docs:
        doc.metadata["parser_used"] = "vision_plus"
    return docs


def _parse_with_docling_rag_api(file_path: str | Path, document_name: str) -> list[Document]:
    api_base = os.getenv("DOCLING_API_BASE")
    password = os.getenv("DOCLING_API_PASSWORD")
    if not api_base or not password:
        raise ValueError("DOCLING_API_BASE and DOCLING_API_PASSWORD must be set")

    client = DoclingRagApiClient(api_base=api_base, password=password)
    result = client.parse_document(file_path)
    docs: list[Document] = []
    for index, chunk in enumerate(result["chunks"]):
        metadata = dict(chunk.get("metadata") or {})
        metadata.setdefault("source", str(file_path))
        metadata["document_name"] = document_name
        metadata.setdefault("chunk_id", index)
        metadata["parser_used"] = "docling_rag"
        docs.append(Document(page_content=chunk.get("page_content", ""), metadata=metadata))

    if not docs:
        raise ValueError("Docling RAG parser returned no chunks")
    return docs


def _parse_document_to_chunks(
    file_path: str | Path,
    *,
    document_name: str,
    parser_choice: str,
    config: dict,
) -> tuple[list[Document], str]:
    choice = (parser_choice or "docling_rag").lower()
    if choice == "pymupdf":
        return _parse_with_pymupdf(file_path, document_name), "pymupdf"
    if choice == "docling_rag":
        return _parse_with_docling_rag_api(file_path, document_name), "docling_rag"
    if choice == "vision_plus":
        return _parse_with_vision_plus(file_path, document_name, config), "vision_plus"
    raise ValueError(f"Unsupported parser_choice: {parser_choice}")


class Source(BaseModel):
    """A source document reference."""

    document_name: str
    relevance_score: float | None = None
    page_number: str | int | None = None


class IndexedDocument(BaseModel):
    """Information about an indexed document."""

    filename: str
    chunk_count: int
    status: Literal["indexed", "processing", "error"] = "indexed"
    error: str | None = None


class IndexResponse(BaseModel):
    """Response from document indexing."""

    collection_id: str
    document_count: int
    chunk_count: int
    documents: list[IndexedDocument]
    status: Literal["success", "error"]
    error: str | None = None
    # The models this collection was built with; its questions run on them too.
    embedding_model: str | None = None
    answer_model: str | None = None


def _collection_models(workflow: object) -> dict[str, str | None]:
    api_config = getattr(workflow, "api_config", None)
    models = {
        "embedding_model": getattr(getattr(workflow, "embedder", None), "model", None),
        "answer_model": api_config.get("model") if isinstance(api_config, dict) else None,
    }
    return {name: value if isinstance(value, str) else None for name, value in models.items()}


class QueryResponse(BaseModel):
    """Response from RAG query."""

    answer: str
    sources: list[Source]
    error: str | None = None


class StatusResponse(BaseModel):
    """Response from status check."""

    collection_id: str | None
    document_count: int
    chunk_count: int
    is_ready: bool


def _index_file(workflow, tmp_path: str, filename: str, parser_choice: str) -> int:
    """Check the page limit, then parse and embed one saved PDF; returns its chunk count.

    Blocking (parsing and embedding take from seconds to minutes): the handler runs it in
    a worker thread.
    """
    import fitz  # PyMuPDF - already available via docling

    doc = fitz.open(tmp_path)
    try:
        page_count = doc.page_count
    finally:
        doc.close()

    max_pages = (
        MAX_PAGES_VISION_PLUS_DEMO
        if parser_choice == "vision_plus"
        else MAX_PAGES_OTHER_PARSERS_DEMO
    )
    if page_count > max_pages:
        raise HTTPException(
            status_code=400,
            detail=(
                f"PDF has {page_count} pages. "
                f"Maximum {max_pages} pages allowed for parser '{parser_choice}'. "
                f"Try a smaller document or switch parser."
            ),
        )

    print(f"[RAG] Starting {file_tag(filename)} ({page_count} pages, parser={parser_choice})")

    parse_start = time.perf_counter()
    chunks, parser_used = _parse_document_to_chunks(
        tmp_path,
        document_name=Path(filename).stem,
        parser_choice=parser_choice,
        config=workflow.api_config,
    )
    parse_duration = time.perf_counter() - parse_start
    print(
        f"[RAG] Parsed {file_tag(filename)}: {len(chunks)} chunks"
        f" in {parse_duration:.1f}s (parser={parser_used})"
    )

    embed_start = time.perf_counter()
    num_chunks = workflow.index_chunk_documents(chunks)
    embed_duration = time.perf_counter() - embed_start
    print(f"[RAG] Embedded {file_tag(filename)}: {num_chunks} chunks in {embed_duration:.1f}s")
    return num_chunks


@router.post("/index", response_model=IndexResponse)
async def index_documents(
    files: list[UploadFile] = File(...),
    collection_id: str | None = Form(None),
    parser_choice: Literal["vision_plus", "docling_rag", "pymupdf"] = Form("docling_rag"),
    user: str = Depends(current_user),
):
    """
    Index PDF documents into the RAG vector store.

    - **files**: PDF files to index
    - **collection_id**: Optional existing collection to add to
    """
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    # Validate file types and sizes
    for file in files:
        if not file.filename:
            raise HTTPException(status_code=400, detail="File has no filename")
        suffix = Path(file.filename).suffix.lower()
        if suffix != ".pdf":
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {suffix}. Only PDF files are supported.",
            )
        # Check file size using underlying file object
        file.file.seek(0, 2)  # Seek to end
        file_size = file.file.tell()
        file.file.seek(0)  # Reset to beginning
        if file_size > MAX_FILE_SIZE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File '{file.filename}' exceeds maximum size of {MAX_FILE_SIZE_MB}MB",
            )

    # An id the server does not know (a cleared or evicted collection, or one the client
    # made up), or another user's collection, starts a new collection under an id made
    # here. The shared example collections take no uploads.
    if (
        collection_id
        and collection_id in RAG_INSTANCES
        and not _is_shared_example(collection_id)
        and owned_by(collection_id, user)
    ):
        coll_id = collection_id
    else:
        evict_collections(make_room=True)
        if len(RAG_INSTANCES) >= MAX_COLLECTIONS:
            raise HTTPException(
                status_code=503,
                detail="The demo is holding as many document collections as it can. "
                "Try again in a few minutes.",
            )
        coll_id = uuid.uuid4().hex
        remember_owner(coll_id, user)

    # Acquire lock for this collection to prevent concurrent modifications
    lock = await _get_collection_lock(coll_id)

    try:
        async with lock:
            with _in_use(coll_id):
                request_start = time.perf_counter()
                workflow = RAG_INSTANCES.get(coll_id)
                if workflow is None:
                    workflow = _build_demo_workflow(get_rag_api_config(), coll_id)
                    RAG_INSTANCES[coll_id] = workflow
                    # Also when a clear or an eviction dropped it while this upload
                    # waited for the lock: the collection is made again for its user.
                    remember_owner(coll_id, user)
                else:
                    touch_owner(coll_id)
                if parser_choice == "vision_plus":
                    require_vision(workflow.api_config)
                indexed_docs: list[IndexedDocument] = []
                total_chunks = 0

                for file in files:
                    # Save uploaded file temporarily
                    suffix = Path(file.filename).suffix.lower()
                    content = await file.read()
                    if (problem := await upload_problem(suffix, content)) is not None:
                        raise HTTPException(status_code=problem.status, detail=problem.message)
                    content = await without_image_metadata(suffix, content)
                    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                        tmp.write(content)
                        tmp_path = tmp.name

                    try:
                        num_chunks = await asyncio.to_thread(
                            _index_file, workflow, tmp_path, file.filename, parser_choice
                        )
                        total_chunks += num_chunks
                        indexed_docs.append(
                            IndexedDocument(
                                filename=file.filename,
                                chunk_count=num_chunks,
                                status="indexed",
                            )
                        )
                    except HTTPException:
                        raise
                    except Exception as e:
                        error_msg = error_detail(e, "Indexing this file")
                        indexed_docs.append(
                            IndexedDocument(
                                filename=file.filename,
                                chunk_count=0,
                                status="error",
                                error=error_msg,
                            )
                        )
                        print(f"[RAG] Error indexing {file_tag(file.filename)}: {type(e).__name__}")
                    finally:
                        Path(tmp_path).unlink(missing_ok=True)

                total_duration = time.perf_counter() - request_start
                print(
                    f"[RAG] Index request completed: {len(files)} file(s),"
                    f" {total_chunks} total chunks in {total_duration:.1f}s"
                )

                return IndexResponse(
                    **_collection_models(workflow),
                    collection_id=coll_id,
                    document_count=len(files),
                    chunk_count=total_chunks,
                    documents=indexed_docs,
                    status="success" if total_chunks > 0 else "error",
                )

    except HTTPException:
        raise
    except ImportError as e:
        raise HTTPException(
            status_code=500, detail=error_detail(e, "Loading the components")
        ) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=error_detail(e)) from e


@router.post("/query", response_model=QueryResponse)
async def query_rag(
    question: str = Form(...),
    collection_id: str = Form(...),
    top_k: int = Form(5),
    user: str = Depends(current_user),
):
    """
    Query the RAG system with a question.

    - **question**: The question to answer
    - **collection_id**: The collection to query
    - **top_k**: Number of chunks to retrieve
    """
    if not question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    workflow = RAG_INSTANCES.get(collection_id) if _reachable(collection_id, user) else None
    if workflow is None:
        raise HTTPException(
            status_code=404, detail="Collection not found. Please index documents first."
        )

    try:
        # Query with non-streaming for simple response. Embedding the question and
        # generating the answer block, so they run in a worker thread.
        with _in_use(collection_id):
            result = await asyncio.to_thread(workflow.ask, question, top_k=top_k, stream=False)

        # Handle empty results gracefully
        if not result.documents:
            return QueryResponse(answer=NO_RESULTS_MESSAGE, sources=[])

        # Extract sources from retrieved documents
        sources: list[Source] = []
        for doc in result.documents:
            meta = doc.metadata
            sources.append(
                Source(
                    document_name=meta.get("document_name", "unknown"),
                    relevance_score=meta.get("relevance_score"),
                    page_number=meta.get("page_number", "unknown"),
                )
            )

        return QueryResponse(
            answer=result.answer if isinstance(result.answer, str) else "".join(result.answer),
            sources=sources,
        )

    except ImportError as e:
        raise HTTPException(
            status_code=500, detail=error_detail(e, "Loading the components")
        ) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=error_detail(e)) from e


@router.post("/query/stream")
async def query_rag_stream(
    question: str = Form(...),
    collection_id: str = Form(...),
    top_k: int = Form(5),
    user: str = Depends(current_user),
):
    """
    Query the RAG system with SSE streaming response.

    Returns Server-Sent Events with progress updates and streamed answer.
    """
    if not question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    workflow = RAG_INSTANCES.get(collection_id) if _reachable(collection_id, user) else None
    if workflow is None:
        raise HTTPException(
            status_code=404, detail="Collection not found. Please index documents first."
        )

    async def event_generator() -> AsyncGenerator[str, None]:
        steps = [
            {"step": 1, "name": "Searching documents", "status": "pending"},
            {"step": 2, "name": "Generating answer", "status": "pending"},
        ]

        yield sse_event("steps", {"steps": steps})

        in_use = contextlib.ExitStack()
        try:
            in_use.enter_context(_in_use(collection_id))

            # Step 1: Retrieve documents
            steps[0]["status"] = "in_progress"
            yield sse_event("step_update", steps[0])

            # Get the retriever to search
            # Check if query contains page number reference (e.g., "page 2", "sivu 3")
            page_filter = extract_page_filter(question)
            # The embedding, the search and each chunk of the answer block on the model
            # or on CPU work, so they run in a worker thread.
            query_embedding = await asyncio.to_thread(workflow.embedder.embed_query, question)
            results = await asyncio.to_thread(
                workflow.vector_store.search, query_embedding, top_k=top_k, filters=page_filter
            )

            # Convert to documents with optional hybrid/rerank
            documents = [doc for doc, _score in results] if results else []

            # Handle empty results gracefully
            if not documents:
                steps[0]["status"] = "completed"
                steps[0]["message"] = "No relevant documents found"
                yield sse_event("step_update", steps[0])
                yield sse_event("sources", {"sources": []})

                steps[1]["status"] = "completed"
                yield sse_event("step_update", steps[1])

                yield sse_event("result", {"answer": NO_RESULTS_MESSAGE, "sources": []})
                return

            # Extract sources
            sources = [_source(doc.metadata) for doc in documents]

            steps[0]["status"] = "completed"
            steps[0]["message"] = f"Found {len(documents)} relevant chunks"
            yield sse_event("step_update", steps[0])
            yield sse_event("sources", {"sources": sources})

            # Step 2: Generate answer with streaming
            steps[1]["status"] = "in_progress"
            yield sse_event("step_update", steps[1])

            # Stream the answer; its citations are built from the retrieved chunks
            # and complete once the stream has ended.
            generator = workflow.answer_generator
            generate_with_citations = getattr(generator, "generate_with_citations", None)
            if generate_with_citations is not None:
                cited = await asyncio.to_thread(
                    generate_with_citations, question, documents, stream=True
                )
                answer = cited.answer
            else:
                cited = None
                answer = await asyncio.to_thread(
                    generator.generate, question, documents, stream=True
                )
            answer_gen = iter(answer)

            collected_answer = []
            while (chunk := await asyncio.to_thread(next, answer_gen, _END)) is not _END:
                collected_answer.append(chunk)
                yield sse_event("answer_chunk", {"chunk": chunk})

            full_answer = "".join(collected_answer)

            steps[1]["status"] = "completed"
            yield sse_event("step_update", steps[1])

            # Send final result with sources limited to the pages actually cited.
            if cited is not None:
                cited_sources = _cited_sources(cited.citations, sources)
            else:
                cited_sources = _filter_sources_by_citations(full_answer, sources)
            yield sse_event(
                "result",
                {
                    "answer": full_answer,
                    "sources": cited_sources,
                },
            )

        except ImportError as e:
            yield sse_event("error", {"message": error_detail(e, "Loading the components")})
        except Exception as e:
            message = error_detail(e)
            for step in steps:
                if step["status"] == "in_progress":
                    step["status"] = "error"
                    step["message"] = message
                    yield sse_event("step_update", step)
                    break
            yield sse_event("error", {"message": message})
        finally:
            in_use.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/status/{collection_id}", response_model=StatusResponse)
async def get_status(collection_id: str, user: str = Depends(current_user)):
    """
    Get the status of a RAG collection.

    - **collection_id**: The collection to check
    """
    if collection_id not in RAG_INSTANCES or not _reachable(collection_id, user):
        return StatusResponse(
            collection_id=None,
            document_count=0,
            chunk_count=0,
            is_ready=False,
        )

    workflow = RAG_INSTANCES[collection_id]
    # The page asks this when it opens: that counts as use.
    _usage(collection_id)[0] = time.monotonic()
    chunk_count = workflow.vector_store.count()

    return StatusResponse(
        collection_id=collection_id,
        document_count=0,  # We don't track this separately
        chunk_count=chunk_count,
        is_ready=chunk_count > 0,
    )


@router.delete("/clear/{collection_id}")
async def clear_collection(collection_id: str, user: str = Depends(current_user)):
    """
    Clear a RAG collection and free resources.

    Idempotent: returns success even if collection doesn't exist
    (e.g., after server restart when client still has old collection ID).
    The shared example collections stay: other visitors are using them, and
    they go on their own once idle.

    - **collection_id**: The collection to clear
    """
    if not _is_shared_example(collection_id) and owned_by(collection_id, user):
        _drop_collection(collection_id)

    return {"status": "success", "message": f"Collection {collection_id} cleared"}


@router.delete("/clear")
async def clear_collections(
    collection_ids: list[str] = Query(..., min_length=1), user: str = Depends(current_user)
):
    """Clear the collections the caller names and owns; nobody else's are touched."""
    cleared = 0
    for collection_id in set(collection_ids):
        if (
            collection_id in RAG_INSTANCES
            and not _is_shared_example(collection_id)
            and owned_by(collection_id, user)
        ):
            _drop_collection(collection_id)
            cleared += 1

    return {"status": "success", "message": f"Cleared {cleared} collections"}


def _example_index_response(
    collection_id: str, chunk_counts: dict[str, int], workflow: object = None
) -> IndexResponse:
    """Build a standard IndexResponse for the example documents (chunks per file name)."""
    return IndexResponse(
        **_collection_models(workflow),
        collection_id=collection_id,
        document_count=len(chunk_counts),
        chunk_count=sum(chunk_counts.values()),
        documents=[
            IndexedDocument(filename=filename, chunk_count=count, status="indexed")
            for filename, count in chunk_counts.items()
        ],
        status="success",
    )


def _loaded_example_counts(workflow: object) -> dict[str, int]:
    """Chunks per example file in an already loaded example collection."""
    counts = dict.fromkeys((d["filename"] for d in EXAMPLE_DOCUMENTS), 0)
    by_name = {d["document_name"]: d["filename"] for d in EXAMPLE_DOCUMENTS}
    for doc in workflow.vector_store._documents:
        filename = by_name.get(doc.metadata.get("document_name"))
        if filename:
            counts[filename] += 1
    return counts


@router.post("/load-example", response_model=IndexResponse)
async def load_example_document(
    parser_choice: Literal["vision_plus", "docling_rag", "pymupdf"] = Form("docling_rag"),
):
    """
    Load the example documents for demo purposes.

    Both documents are parsed with the chosen parser and indexed into one collection, which is
    kept in memory, so the next request for the same parser returns at once.
    """
    config = get_rag_api_config()
    if parser_choice == "vision_plus":
        require_vision(config)
    # One shared example collection per parser and per model pair: vectors of one
    # embedding model cannot be searched with another.
    example_collection_id = f"{EXAMPLE_COLLECTION_PREFIX}-{parser_choice}"
    chosen = request_server_model()
    if chosen is not None and config.get("model") == chosen.model:
        slug = re.sub(r"[^a-z0-9]+", "-", chosen.id.lower()).strip("-")
        example_collection_id += f"-{slug}"

    # If already loaded, return existing collection
    if example_collection_id in RAG_INSTANCES:
        workflow = RAG_INSTANCES[example_collection_id]
        _usage(example_collection_id)[0] = time.monotonic()
        return _example_index_response(
            example_collection_id, _loaded_example_counts(workflow), workflow
        )

    # Acquire lock
    lock = await _get_collection_lock(example_collection_id)

    async with lock:
        # Double-check after acquiring lock
        if example_collection_id in RAG_INSTANCES:
            workflow = RAG_INSTANCES[example_collection_id]
            return _example_index_response(
                example_collection_id, _loaded_example_counts(workflow), workflow
            )

        try:
            missing = [
                d["filename"]
                for d in EXAMPLE_DOCUMENTS
                if not (EXAMPLE_DIR / d["filename"]).exists()
            ]
            if missing:
                raise HTTPException(
                    status_code=500,
                    detail="Example documents not found. Please contact administrator.",
                )

            evict_collections(make_room=True)
            workflow = _build_demo_workflow(config, example_collection_id)

            chunk_counts: dict[str, int] = {}
            for document in EXAMPLE_DOCUMENTS:
                chunks, parser_used = await asyncio.to_thread(
                    _parse_document_to_chunks,
                    EXAMPLE_DIR / document["filename"],
                    document_name=document["document_name"],
                    parser_choice=parser_choice,
                    config=config,
                )
                chunk_counts[document["filename"]] = await asyncio.to_thread(
                    workflow.index_chunk_documents, chunks
                )
                print(f"Loaded example {document['filename']} using parser: {parser_used}")

            RAG_INSTANCES[example_collection_id] = workflow
            _usage(example_collection_id)[0] = time.monotonic()

            return _example_index_response(example_collection_id, chunk_counts, workflow)

        except HTTPException:
            raise
        except ImportError as e:
            raise HTTPException(
                status_code=500, detail=error_detail(e, "Loading the components")
            ) from e
        except Exception as e:
            raise HTTPException(
                status_code=500, detail=error_detail(e, "Loading the example document")
            ) from e
