"""Transcriber router - Audio/video transcription endpoints"""

import asyncio
import os
import subprocess
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

try:
    from utils import get_transcription_api_config, validate_audio_file_size
    from utils.config import gemini_speech_config, server_api_config
    from utils.model_allow_list import (
        DIALECT_MODEL,
        check_model,
        dialect_server,
        transcriber_page_models,
    )
    from utils.model_settings import request_server_model
except ImportError:
    from api.utils import get_transcription_api_config, validate_audio_file_size
    from api.utils.config import gemini_speech_config, server_api_config
    from api.utils.model_allow_list import (
        DIALECT_MODEL,
        check_model,
        dialect_server,
        transcriber_page_models,
    )
    from api.utils.model_settings import request_server_model
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

try:
    from utils.upload_check import upload_problem, without_image_metadata
except ImportError:
    from api.utils.upload_check import upload_problem, without_image_metadata

try:
    from utils.errors import error_detail
except ImportError:
    from api.utils.errors import error_detail

try:
    from utils.model_settings import request_is_staff
except ImportError:
    from api.utils.model_settings import request_is_staff

router = APIRouter()

# The longest recording a visitor may transcribe; the GAIK team (the demo account,
# Haaga-Helia addresses, the admin: lib/model-tier.ts) has no limit.
MAX_AUDIO_MINUTES = int(os.getenv("TRANSCRIBER_MAX_MINUTES", "30"))


def _audio_seconds(path: str) -> float | None:
    """The recording's length from ffprobe, or None when it cannot be read."""
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return float(out.stdout.strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def too_long_detail(seconds: float | None) -> str | None:
    """Why a recording is refused for being too long, or None when it may run."""
    if seconds is None or seconds <= MAX_AUDIO_MINUTES * 60:
        return None
    return (
        f"Recordings can be up to {MAX_AUDIO_MINUTES} minutes; "
        f"this one is {seconds / 60:.0f} minutes. Cut it shorter and try again."
    )


class TranscriptSegment(BaseModel):
    start: float | None = None
    end: float | None = None
    speaker: str | None = None
    text: str | None = None


class CorrectionSummary(BaseModel):
    total_changes: int
    insertions: int
    deletions: int
    substitutions: int


class DiffChunk(BaseModel):
    kind: str
    original: str = ""
    corrected: str = ""


class TranscribeResponse(BaseModel):
    filename: str
    raw_transcript: str
    enhanced_transcript: str | None
    corrected_transcript: str | None = None
    correction_summary: CorrectionSummary | None = None
    diff_chunks: list[DiffChunk] | None = None
    job_id: str
    segments: list[TranscriptSegment] | None = None
    used_fallback: bool = False
    fallback_reason: str | None = None
    transcription_model: str | None = None
    # How long the recording is, and how long the transcription took, in seconds.
    audio_duration_s: float | None = None
    duration_s: float | None = None
    # Subtitle files made from the timed segments (the HH server only).
    srt_content: str | None = None
    vtt_content: str | None = None
    # Token counts, or audio seconds, of the transcription requests.
    usage: dict[str, int] | None = None


@router.post("", response_model=TranscribeResponse)
async def transcribe_audio(
    file: UploadFile = File(...),
    custom_context: str = Form(""),
    enhanced: bool = Form(False),
    compress_audio: bool = Form(True),
    language: str = Form("auto"),
    diarization: bool = Form(False),
    speaker_count: int | None = Form(None),
    min_speakers: int | None = Form(None),
    max_speakers: int | None = Form(None),
    initial_prompt: str | None = Form(None),
    prefer_local_first: bool = Form(True),
    fix_transcription_errors: bool = Form(False),
    enhanced_transcript_instructions: str | None = Form(None),
    # A Gemini model instead of the HH server and the server's own cloud model, or
    # the dialect model (DIALECT_MODEL), which runs on the HH server like its Whisper.
    transcription_model: str | None = Form(None),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")
    check_model(transcription_model, transcriber_page_models(), "transcription model")
    # check_model does not limit a request on the user's own key: the dialect model
    # still needs its server.
    dialect = dialect_server() if transcription_model == DIALECT_MODEL else None
    if transcription_model == DIALECT_MODEL and dialect is None:
        raise HTTPException(
            status_code=422, detail="The Finnish dialect model is not available on this demo."
        )

    enhanced = fix_transcription_errors

    # A picked Aitta model transcribes with Aitta's Whisper and nothing else:
    # no local server first, no other model behind it.
    chosen = request_server_model()
    if chosen is not None:
        aitta = chosen.provider == "aitta"
    else:
        # No pick: a deployment whose own model is on Aitta transcribes there too.
        try:
            aitta = server_api_config().get("provider") == "aitta"
        except HTTPException:
            aitta = False
    use_azure = bool(os.getenv("AZURE_API_KEY"))
    if not use_azure and not aitta and not transcription_model:
        raise HTTPException(
            status_code=500,
            detail="AZURE_API_KEY environment variable must be set",
        )

    suffix = Path(file.filename).suffix.lower()
    supported = [".mp3", ".wav", ".m4a", ".mp4", ".webm", ".ogg", ".flac"]
    if suffix not in supported:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {suffix}. Supported: {', '.join(supported)}",
        )

    content = await validate_audio_file_size(file)
    if (problem := await upload_problem(suffix, content)) is not None:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    content = await without_image_metadata(suffix, content)
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        if not request_is_staff():
            seconds = await asyncio.to_thread(_audio_seconds, tmp_path)
            if (detail := too_long_detail(seconds)) is not None:
                raise HTTPException(status_code=413, detail=detail)

        from gaik.software_components.transcriber import Transcriber, get_openai_config

        local_api_base = os.getenv("LOCAL_TRANSCRIBER_API_BASE")
        local_api_key = os.getenv("LOCAL_TRANSCRIBER_API_KEY")
        # The name a run on the HH server reports as its model.
        local_model = "whisper_local"
        # The api_config of that run: the dialect server's address, set in the
        # deployment's own environment, is allowed to receive its key.
        local_extra: dict = {}
        if dialect is not None:
            # The dialect model first, the server's own cloud model if it fails.
            config = (
                get_transcription_api_config() if aitta else get_openai_config(use_azure=use_azure)
            )
            local_api_base, local_api_key = dialect
            local_model = DIALECT_MODEL
            local_extra = {"allowed_endpoint_hosts": [local_api_base]}
            prefer_local_first = True
        elif transcription_model:
            config = gemini_speech_config(transcription_model)
            prefer_local_first = False
        elif aitta:
            config = get_transcription_api_config()
            prefer_local_first = False
        else:
            config = get_openai_config(use_azure=use_azure)

        transcriber_kwargs = {
            "api_config": config,
            "output_dir": tempfile.gettempdir(),
            "enhanced_transcript": enhanced,
            "enhanced_transcript_instructions": enhanced_transcript_instructions,
            "compress_audio": compress_audio,
            "language": language,
            "diarization": diarization,
            "speaker_count": speaker_count,
            "min_speakers": min_speakers,
            "max_speakers": max_speakers,
            "initial_prompt": initial_prompt,
            "local_api_base": local_api_base,
            "local_api_key": local_api_key,
        }

        cloud_model = config.get("transcription_model", "whisper")

        def transcribe():
            """The result, the model that made it, and why the local one was not used.

            Blocking (minutes for a long recording): runs in a worker thread, so the
            event loop keeps serving every other request meanwhile.
            """
            if prefer_local_first and local_api_base and local_api_key:
                try:
                    transcriber = Transcriber(
                        **{**transcriber_kwargs, "api_config": {**config, **local_extra}},
                        transcription_model="whisper_local",
                    )
                    return (
                        transcriber.transcribe(file_path=tmp_path, custom_context=custom_context),
                        local_model,
                        None,
                    )
                except Exception as exc:
                    print(f"Local transcription failed: {exc}")
                    print("Falling back to configured transcription model.")
                    reason = _categorize_fallback_reason(exc)
                    transcriber = Transcriber(**transcriber_kwargs)
                    return (
                        transcriber.transcribe(file_path=tmp_path, custom_context=custom_context),
                        cloud_model,
                        reason,
                    )
            if prefer_local_first:
                print(
                    "prefer_local_first=True but local_api_base/local_api_key are not configured; "
                    "using configured transcription model instead."
                )
            transcriber = Transcriber(**transcriber_kwargs)
            return (
                transcriber.transcribe(file_path=tmp_path, custom_context=custom_context),
                cloud_model,
                None,
            )

        result, transcription_model_used, fallback_reason = await asyncio.to_thread(transcribe)
        used_fallback = fallback_reason is not None

        corrected_transcript = None
        correction_summary = None
        diff_chunks = None
        if fix_transcription_errors and result.enhanced_transcript:
            corrected_transcript = result.enhanced_transcript
            correction_summary = _summarize_corrections(
                result.raw_transcript,
                corrected_transcript,
            )
            diff_chunks = _build_diff_chunks(
                result.raw_transcript,
                corrected_transcript,
            )

        return TranscribeResponse(
            filename=file.filename,
            raw_transcript=result.raw_transcript,
            enhanced_transcript=result.enhanced_transcript,
            corrected_transcript=corrected_transcript,
            correction_summary=correction_summary,
            diff_chunks=diff_chunks,
            job_id=result.job_id,
            # The HH server times every segment, with or without speaker detection.
            segments=result.segments or None,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason,
            transcription_model=transcription_model_used,
            audio_duration_s=result.audio_duration_s,
            duration_s=result.duration_s,
            srt_content=result.srt_content,
            vtt_content=result.vtt_content,
            usage=result.usage or None,
        )
    except HTTPException:
        raise
    except ImportError as e:
        raise HTTPException(
            status_code=500, detail=error_detail(e, "Loading the transcriber")
        ) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=error_detail(e)) from e
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _categorize_fallback_reason(exc: Exception) -> str:
    causes: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None:
        causes.append(current)
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)

    for cause in causes:
        cause_type = type(cause).__name__.lower()
        cause_str = str(cause).lower()
        if "connectionrefused" in cause_type or "connection refused" in cause_str:
            return "Local transcriber server is not reachable (connection refused)"
        if "timeout" in cause_type or "timed out" in cause_str:
            return "Local transcriber server timed out"
        if "name or service not known" in cause_str or "nodename nor servname" in cause_str:
            return "Local transcriber hostname could not be resolved (DNS)"

    return f"Local transcription failed ({type(exc).__name__})"


def _summarize_corrections(original_text: str, corrected_text: str) -> CorrectionSummary:
    original_tokens = original_text.split()
    corrected_tokens = corrected_text.split()
    matcher = SequenceMatcher(a=original_tokens, b=corrected_tokens)

    insertions = 0
    deletions = 0
    substitutions = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            insertions += j2 - j1
        elif tag == "delete":
            deletions += i2 - i1
        elif tag == "replace":
            a_len = i2 - i1
            b_len = j2 - j1
            substitutions += min(a_len, b_len)
            if b_len > a_len:
                insertions += b_len - a_len
            elif a_len > b_len:
                deletions += a_len - b_len

    return CorrectionSummary(
        total_changes=insertions + deletions + substitutions,
        insertions=insertions,
        deletions=deletions,
        substitutions=substitutions,
    )


def _build_diff_chunks(original_text: str, corrected_text: str) -> list[DiffChunk]:
    original_tokens = original_text.split()
    corrected_tokens = corrected_text.split()
    matcher = SequenceMatcher(a=original_tokens, b=corrected_tokens)
    chunks: list[DiffChunk] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        chunks.append(
            DiffChunk(
                kind=tag,
                original=" ".join(original_tokens[i1:i2]),
                corrected=" ".join(corrected_tokens[j1:j2]),
            )
        )

    return chunks
