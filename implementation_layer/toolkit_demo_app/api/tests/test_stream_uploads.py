"""A streamed upload is needed only while transcription or parsing runs."""

import asyncio
import io
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from api.routers import dental_transcription, diary, pipeline
from api.utils import config
from api.utils.upload_check import UNREADABLE_IMAGE_MESSAGE
from fastapi import HTTPException, UploadFile

pytestmark = pytest.mark.asyncio

AUDIO = b"ID3audio"
DOCUMENT = b"%PDF-1.7\n"


@pytest.fixture(autouse=True)
def local_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_BASE", "http://localhost")
    monkeypatch.setenv("LOCAL_TRANSCRIBER_API_KEY", "unused")
    monkeypatch.setenv("DEMO_MALWARE_SCAN", "off")
    for module in (pipeline, diary, dental_transcription):
        monkeypatch.setattr(module, "remember_owner", lambda *args: None)


@pytest.mark.parametrize(
    "route, name, data",
    [
        (pipeline.audio_pipeline_stream, "audio.mp3", AUDIO),
        (pipeline.document_pipeline_stream, "document.pdf", DOCUMENT),
        (diary.diary_audio_pipeline_stream, "diary.mp3", AUDIO),
        (dental_transcription.dental_transcription_stream, "lecture.mp3", AUDIO),
    ],
)
@pytest.mark.parametrize("start", [False, True])
async def test_disconnect_before_processing_leaves_no_file(route, name, data, start, tmp_path):
    response = await route(file=UploadFile(io.BytesIO(data), filename=name))
    stream = response.body_iterator
    if start:
        assert (await anext(stream)).startswith("event: steps")
    await stream.aclose()
    assert not list(tmp_path.iterdir())


async def test_parser_error_removes_the_upload_before_reporting_failure(tmp_path, monkeypatch):
    seen = []

    async def parse(path, suffix, parser_type):
        seen.append(Path(path).read_bytes())
        raise HTTPException(400, "Invalid document")

    monkeypatch.setattr(pipeline, "run_parser", parse)
    monkeypatch.setattr(pipeline, "get_api_config", lambda: {})
    response = await pipeline.document_pipeline_stream(
        file=UploadFile(io.BytesIO(DOCUMENT), filename="test.pdf"), parser_type="auto"
    )
    async for event in response.body_iterator:
        if event.startswith("event: error"):
            assert seen == [DOCUMENT]
            assert not list(tmp_path.iterdir())
            break
    else:
        pytest.fail("Missing parser error")
    await response.body_iterator.aclose()


async def test_image_cleanup_error_uses_the_stream_error_format():
    broken = b"\xff\xd8\xff\xfe\x00\x10short"
    response = await pipeline.document_pipeline_stream(
        file=UploadFile(io.BytesIO(broken), filename="broken.jpg")
    )
    assert [event async for event in response.body_iterator] == [
        pipeline.sse_event("error", {"message": UNREADABLE_IMAGE_MESSAGE})
    ]


@pytest.mark.parametrize(
    "validate, limit",
    [
        (config.validate_audio_file_size, "MAX_AUDIO_FILE_SIZE_BYTES"),
        (config.validate_file_size, "MAX_FILE_SIZE_BYTES"),
    ],
)
async def test_size_check_reads_at_most_one_byte_past_limit(validate, limit, monkeypatch):
    monkeypatch.setattr(config, limit, 8)
    upload = UploadFile(io.BytesIO(b"x" * 100))
    with pytest.raises(HTTPException) as exc:
        await validate(upload)
    assert exc.value.status_code == 413
    assert upload.file.tell() <= 9

    exact = UploadFile(io.BytesIO(b"x" * 8))
    assert await validate(exact) == b"x" * 8
    assert exact.file.tell() == 0


async def test_cancel_during_transcription_keeps_file_until_worker_finishes(tmp_path, monkeypatch):
    started = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    loop = asyncio.get_running_loop()
    seen = []

    def transcribe(audio_path, **kwargs):
        loop.call_soon_threadsafe(started.set)
        try:
            release.wait(timeout=10)
            seen.append(Path(audio_path).read_bytes())
        finally:
            finished.set()

    monkeypatch.setattr("gaik.software_components.transcriber.whisper_local.transcribe", transcribe)
    response = await dental_transcription.dental_transcription_stream(
        file=UploadFile(io.BytesIO(AUDIO), filename="test.mp3")
    )
    stream = response.body_iterator
    assert (await anext(stream)).startswith("event: steps")
    assert (await anext(stream)).startswith("event: step_update")
    task = asyncio.create_task(anext(stream))
    try:
        await asyncio.wait_for(started.wait(), timeout=10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 10)
    assert seen == [AUDIO]
    for _ in range(100):
        if not list(tmp_path.iterdir()):
            break
        await asyncio.sleep(0.01)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["cleanup", "provider"])
async def test_only_local_transcription_failure_retries_in_cloud(failure, monkeypatch):
    calls = []

    class Transcriber:
        def __init__(self, transcription_model="cloud", **kwargs):
            self.model = transcription_model

        def transcribe(self, file_path, **kwargs):
            calls.append(self.model)
            if failure == "provider" and self.model == "whisper_local":
                raise TimeoutError
            return object()

    if failure == "cleanup":
        temporary_upload = pipeline.temporary_upload

        @contextmanager
        def fail_after_cleanup(suffix, content):
            with temporary_upload(suffix, content) as path:
                yield path
            raise PermissionError

        monkeypatch.setattr(pipeline, "temporary_upload", fail_after_cleanup)

    monkeypatch.setattr(pipeline, "get_api_config", lambda: {})
    monkeypatch.setattr(pipeline, "get_transcription_api_config", lambda: {})
    monkeypatch.setattr("gaik.software_components.transcriber.Transcriber", Transcriber)
    response = await pipeline.audio_pipeline_stream(
        file=UploadFile(io.BytesIO(AUDIO), filename="test.mp3"),
        custom_context="",
        prefer_local_first=True,
        fix_transcription_errors=False,
    )
    stream = response.body_iterator
    try:
        assert (await anext(stream)).startswith("event: steps")
        assert "in_progress" in await anext(stream)
        update = await anext(stream)
        if failure == "cleanup":
            assert calls == ["whisper_local"]
            assert "error" in update
        else:
            assert calls == ["whisper_local", "cloud"]
            assert "completed" in update
    finally:
        await stream.aclose()
