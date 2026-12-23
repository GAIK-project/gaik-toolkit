"""
GAIK Toolkit Demo API

FastAPI backend that provides REST endpoints for the GAIK toolkit components.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
# gaik's tabular loader names the uploaded file (and the table made from it) in its INFO
# lines; the demo keeps the file under the user's name, so those lines stay out.
logging.getLogger("gaik.software_components.tabular_agent").setLevel(logging.WARNING)

# Load .env.local from toolkit_demo_app folder - must be before other imports
env_path = Path(__file__).parent.parent / ".env.local"
load_dotenv(env_path, override=True)
# LiteLLM (the Gemini models' connector) would fetch its price list from GitHub when
# first imported; its bundled copy is enough, and the pod makes no outbound call.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from fastapi import FastAPI, Request  # noqa: E402, I001
from fastapi.exception_handlers import http_exception_handler  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from gaik import __version__ as gaik_version  # noqa: E402

try:
    from routers import model_settings
    from utils.ai_marking import AIMarkMiddleware
    from utils.audit import AuditMiddleware
    from utils.caller import NamedUserMiddleware
    from utils.errors import is_provider_busy, public_error
    from utils.model_settings import ModelSettingsMiddleware
    from utils.ops import OpsMiddleware
    from utils.upload_limits import UploadLimitMiddleware
except ImportError:
    from api.routers import model_settings
    from api.utils.ai_marking import AIMarkMiddleware
    from api.utils.audit import AuditMiddleware
    from api.utils.caller import NamedUserMiddleware
    from api.utils.errors import is_provider_busy, public_error
    from api.utils.model_settings import ModelSettingsMiddleware
    from api.utils.ops import OpsMiddleware
    from api.utils.upload_limits import UploadLimitMiddleware

try:
    # Docker: routers/ is in same directory as main.py
    from routers import (
        ai_act_screening,
        classifier,
        dental_transcription,
        diary,
        extractor,
        knowledge_curator,
        knowledge_synthesis,
        llm_judge,
        luvata_order,
        parser,
        pipeline,
        postgres_agent,
        rag,
        report_writer,
        report_writer_v2,
        schema_generator,
        source_normalizer,
        tabular_agent,
        text_to_speech,
        transcriber,
        video_search,
        vision_extractor,
        web_scraper,
    )
except ImportError:
    # Local dev: running from project root with api.main:app
    from api.routers import (
        ai_act_screening,
        classifier,
        dental_transcription,
        diary,
        extractor,
        knowledge_curator,
        knowledge_synthesis,
        llm_judge,
        luvata_order,
        parser,
        pipeline,
        postgres_agent,
        rag,
        report_writer,
        report_writer_v2,
        schema_generator,
        source_normalizer,
        tabular_agent,
        text_to_speech,
        transcriber,
        video_search,
        vision_extractor,
        web_scraper,
    )

# The first Solution Wizard's router imports the optional `claude_agent_sdk` at
# module load. Import it defensively, so a load failure turns off only the
# wizard and not the whole API with every other demo.
try:
    try:
        from routers import solution_wizard
    except ImportError:
        from api.routers import solution_wizard
except Exception as exc:  # noqa: BLE001
    solution_wizard = None
    logger.warning("Solution Wizard router unavailable; disabling it (%s)", type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("GAIK Demo API starting...")
    cleanup_task = asyncio.create_task(dental_transcription._cleanup_old_subtitles())
    pdf_cleanup_task = asyncio.create_task(pipeline.cleanup_old_pdfs())
    rag_cleanup_task = asyncio.create_task(rag.cleanup_idle_collections())
    tabular_cleanup_task = asyncio.create_task(tabular_agent.cleanup_idle_sessions())
    wizard_cleanup_task = (
        asyncio.create_task(solution_wizard.cleanup_idle_sessions())
        if solution_wizard is not None
        else None
    )
    yield
    # Shutdown
    cleanup_task.cancel()
    pdf_cleanup_task.cancel()
    rag_cleanup_task.cancel()
    tabular_cleanup_task.cancel()
    if wizard_cleanup_task is not None:
        wizard_cleanup_task.cancel()
    logger.info("GAIK Demo API shutting down...")


# The interactive docs and the OpenAPI description are for local development. They
# are off unless DEMO_API_DOCS=true (.env.example sets it for a local run); the
# container image does not set it.
API_DOCS = os.getenv("DEMO_API_DOCS", "").strip().lower() in {"1", "true", "yes"}

app = FastAPI(
    title="GAIK Toolkit Demo API",
    description="REST API for GAIK toolkit components",
    version=gaik_version,
    lifespan=lifespan,
    redirect_slashes=False,
    docs_url="/docs" if API_DOCS else None,
    redoc_url="/redoc" if API_DOCS else None,
    openapi_url="/openapi.json" if API_DOCS else None,
)

# Each route's body limit and file count, held while the body arrives
# (utils/upload_limits.py). Innermost, so the request trace still sees a refusal.
app.add_middleware(UploadLimitMiddleware)
# A state-changing request from outside the pod names its user (utils/caller.py).
# Outside the upload limit, so a refused request's body is never read.
app.add_middleware(NamedUserMiddleware)
# CORS for Next.js frontend (allowing all origins for cluster-internal usage)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(ModelSettingsMiddleware)
app.add_middleware(OpsMiddleware)
# Marks the generated-file downloads as AI-generated (utils/ai_marking.py).
app.add_middleware(AIMarkMiddleware)
# One audit line per run or per-user read: user id, route template, status (utils/audit.py).
app.add_middleware(AuditMiddleware)


@app.exception_handler(StarletteHTTPException)
async def busy_provider_handler(request: Request, exc: StarletteHTTPException):
    """A route's 500 raised from a model provider that refused the request as over its
    limit or out of capacity goes out as 503 (utils/errors.py, is_provider_busy): the
    same request may work in a few minutes, or on another model. The detail stays."""
    if exc.status_code == 500 and is_provider_busy(exc):
        return JSONResponse(status_code=503, content={"detail": exc.detail}, headers=exc.headers)
    return await http_exception_handler(request, exc)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global exception handler for unhandled errors: an error id, never the exception text."""
    status = 503 if is_provider_busy(exc) else 500
    return JSONResponse(status_code=status, content={"detail": public_error(exc)})


# Include routers
app.include_router(model_settings.router, prefix="/model-settings", tags=["Model settings"])
app.include_router(parser.router, prefix="/parse", tags=["Parser"])
app.include_router(ai_act_screening.router, prefix="/ai-act-screening", tags=["AI Act screening"])
app.include_router(classifier.router, prefix="/classify", tags=["Classifier"])
app.include_router(extractor.router, prefix="/extract", tags=["Extractor"])
app.include_router(
    schema_generator.router,
    prefix="/schema-generator",
    tags=["Schema Generator"],
)
app.include_router(
    vision_extractor.router,
    prefix="/extract-vision",
    tags=["Vision Extractor"],
)
app.include_router(transcriber.router, prefix="/transcribe", tags=["Transcriber"])
app.include_router(text_to_speech.router, prefix="/text-to-speech", tags=["Text-to-Speech"])
app.include_router(pipeline.router, prefix="/pipeline", tags=["Pipeline"])
app.include_router(rag.router, prefix="/rag", tags=["RAG"])
app.include_router(postgres_agent.router, prefix="/postgres-agent", tags=["Postgres Agent"])
app.include_router(tabular_agent.router, prefix="/tabular-agent", tags=["Tabular Agent"])
app.include_router(diary.router, prefix="/diary", tags=["Diary"])
app.include_router(
    dental_transcription.router,
    prefix="/dental-transcribe",
    tags=["Video Transcription"],
)
app.include_router(video_search.router, prefix="/video-search", tags=["Video Search"])
app.include_router(luvata_order.router, tags=["Luvata Order"])
app.include_router(llm_judge.router, prefix="/llm-judge", tags=["LLM Judge"])
app.include_router(report_writer.router, prefix="/report-writer", tags=["Report Writer"])
app.include_router(report_writer_v2.router, prefix="/report-writer-v2", tags=["Report Writer v2"])
app.include_router(
    source_normalizer.router, prefix="/source-normalizer", tags=["Source Normalizer"]
)
app.include_router(
    knowledge_curator.router, prefix="/knowledge-curator", tags=["Knowledge Curator"]
)
app.include_router(
    knowledge_synthesis.router, prefix="/knowledge-synthesis", tags=["Knowledge Synthesis"]
)
app.include_router(web_scraper.router, prefix="/web-scraper", tags=["Web Scraper"])
if solution_wizard is not None:
    app.include_router(solution_wizard.router, prefix="/wizard", tags=["Solution Wizard"])


@app.get("/health")
async def health_check():
    """Health check endpoint; ``uploads_scanned`` says whether uploads pass the malware check."""
    try:
        from utils import malware_scan
    except ImportError:
        from api.utils import malware_scan
    return {
        "status": "ok",
        "service": "gaik-demo-api",
        "uploads_scanned": malware_scan.enabled(),
    }


@app.get("/")
async def root():
    """Root endpoint with API info"""
    return {
        "name": "GAIK Toolkit Demo API",
        "version": gaik_version,
        **({"docs": "/docs"} if API_DOCS else {}),
        "endpoints": {
            "parse": "/parse - Document parsing (PDF, DOCX)",
            "classify": "/classify - Document classification",
            "extract": "/extract - Data extraction",
            "schema-generator": (
                "/schema-generator - Generate Pydantic extraction schemas from natural language"
            ),
            "extract-vision": (
                "/extract-vision - Single-pass vision extraction (PDF/image → structured data)"
            ),
            "transcribe": "/transcribe - Audio/video transcription",
            "text-to-speech": "/text-to-speech - Text-to-speech audio generation",
            "pipeline": "/pipeline - End-to-end pipelines (audio/document to structured data)",
            "rag": "/rag - RAG pipeline (document indexing and Q&A with citations)",
            "postgres-agent": "/postgres-agent - PostgreSQL text-to-SQL query agent",
            "tabular-agent": "/tabular-agent - CSV/Excel text-to-SQL query agent (DuckDB)",
            "diary": "/diary - Construction diary (Työmaapäiväkirja) workflow",
            "dental-transcribe": "/dental-transcribe - Dental transcription with SRT/VTT subtitles",
            "video-search": "/video-search - Semantic dental video search (pgvector)",
            "luvata-order": "/luvata-order - Luvata ABB order processing with BOM matching",
            "llm-judge": "/llm-judge - LLM-as-judge: text-pair, hallucinations, validate, panel",
            "web-scraper": "/web-scraper - Crawl an allowed site and extract structured data",
        },
    }
