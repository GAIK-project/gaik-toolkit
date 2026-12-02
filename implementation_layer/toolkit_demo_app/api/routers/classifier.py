"""Classifier router - Document classification endpoints"""

import tempfile
from pathlib import Path
from typing import Literal

try:
    from utils import get_api_config, validate_file_size
except ImportError:
    from api.utils import get_api_config, validate_file_size
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

try:
    from utils.model_settings import provider_error_detail
except ImportError:
    from api.utils.model_settings import provider_error_detail

try:
    from utils.upload_check import upload_problem, without_image_metadata
except ImportError:
    from api.utils.upload_check import upload_problem, without_image_metadata

try:
    from utils.errors import ProviderTextError, error_detail, error_status
except ImportError:
    from api.utils.errors import ProviderTextError, error_detail, error_status

router = APIRouter()

# How gaik's DocumentClassifier begins the reasoning of a model call that failed. It
# keeps only the start of the error's text ("Classification error: 429
# RESOURCE_EXHAUSTED. ...").
_FAILED_CALL = "Classification error:"


@router.post("")
async def classify_document(
    file: UploadFile = File(...),
    classes: str = Form("invoice,receipt,contract,report"),
    parser: Literal["auto", "pymupdf", "docx", "vision"] = Form("auto"),
):
    """
    Classify a document into predefined categories.

    - **file**: The document file to classify
    - **classes**: Comma-separated list of possible classes
    - **parser**: Parser to use for text extraction
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    suffix = Path(file.filename).suffix.lower()

    if suffix not in [".pdf", ".docx", ".png", ".jpg", ".jpeg"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {suffix}",
        )

    # Validate file size and save temporarily
    content = await validate_file_size(file)
    if (problem := await upload_problem(suffix, content)) is not None:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    content = await without_image_metadata(suffix, content)
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        from gaik.software_components.doc_classifier import DocumentClassifier

        config = get_api_config()
        classifier = DocumentClassifier(config)

        class_list = [c.strip() for c in classes.split(",")]

        # Auto-detect parser
        parser_to_use = None
        if parser != "auto":
            parser_to_use = parser
        elif suffix == ".docx":
            parser_to_use = "docx"

        results = await run_in_threadpool(
            classifier.classify,
            file_or_dir=tmp_path,
            classes=class_list,
            parser=parser_to_use,
        )

        # Get result for our file
        filename = Path(tmp_path).name
        result = results.get(filename, {})

        # The component answers a failed model call as the class "unknown". That is
        # no classification: it goes out as the error it was (except below: 503 for
        # a busy provider, else 500 with an error id), never as a result, and
        # without the provider's text.
        reasoning = result.get("reasoning", "")
        if result.get("class") == "unknown" and reasoning.startswith(_FAILED_CALL):
            raise ProviderTextError(reasoning.removeprefix(_FAILED_CALL))

        return {
            "filename": file.filename,
            "classification": result.get("class", "unknown"),
            "confidence": result.get("confidence", 0.0),
            "reasoning": reasoning,
        }

    except ImportError as e:
        raise HTTPException(
            status_code=500, detail=error_detail(e, "Loading the classifier")
        ) from e
    except Exception as e:
        raise HTTPException(status_code=error_status(e), detail=provider_error_detail(e)) from e
    finally:
        Path(tmp_path).unlink(missing_ok=True)
