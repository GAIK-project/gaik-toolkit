"""Speech to text and text to speech through gaik's LiteLLM connector."""

from __future__ import annotations

import io
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("litellm")

from gaik.software_components.llm import create_llm_client, litellm_provider  # noqa: E402

AZURE = {
    "provider": "litellm",
    "model": "gpt-4o",
    "litellm_provider": "azure",
    "api_key": "k",
    "base_url": "https://res1.openai.azure.com",
    "api_version": "2025-03-01-preview",
    "transcription_model": "whisper",
    "speech_model": "tts",
}


def _audio() -> io.BytesIO:
    file = io.BytesIO(b"RIFF....WAVEfmt ")
    file.name = "clip.wav"
    return file


@pytest.fixture
def waits(monkeypatch):
    from gaik.software_components.llm import retries

    slept: list[float] = []
    monkeypatch.setattr(retries.time, "sleep", slept.append)
    return slept


def test_the_request_litellm_sends_azure(monkeypatch):
    """Through LiteLLM's own request building, with the HTTP call stubbed."""
    sent: list[httpx.Request] = []

    def send(self, request, **kwargs):
        sent.append(request)
        if request.url.path.endswith("/transcriptions"):
            body = {"text": "hei maailma", "usage": {"type": "duration", "seconds": 3.2}}
            return httpx.Response(200, json=body, request=request)
        return httpx.Response(200, content=b"MP3", request=request)

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(httpx.Client, "send", send)
    client = create_llm_client(AZURE)

    transcript = client.transcribe(_audio(), language="fi")
    audio = client.speech("hei", voice="alloy")

    assert (transcript.text, transcript.usage, transcript.model) == (
        "hei maailma",
        {"audio_seconds": 4},
        "whisper",
    )
    assert audio == b"MP3"
    assert [request.url.path for request in sent] == [
        "/openai/deployments/whisper/audio/transcriptions",
        "/openai/deployments/tts/audio/speech",
    ]
    assert all(request.headers["api-key"] == "k" for request in sent)


def _stub(monkeypatch, name, *replies):
    seen: list[dict] = []
    queue = list(replies)

    def call(**kwargs):
        file = kwargs.get("file")
        seen.append({**kwargs, "read": file.read() if file is not None else None})
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(litellm_provider.litellm, name, call)
    return seen


def _busy():
    return litellm_provider.litellm.RateLimitError(
        message="busy", model="whisper", llm_provider="azure"
    )


def test_a_busy_transcription_waits_and_sends_the_whole_file_again(monkeypatch, waits):
    reply = SimpleNamespace(text="ok", usage=None)
    seen = _stub(monkeypatch, "transcription", _busy(), reply)

    transcript = create_llm_client(AZURE).transcribe(
        _audio(), prompt="names", response_format="srt"
    )

    assert transcript.text == "ok" and transcript.usage == {}
    assert waits == [1]
    assert [call["read"] for call in seen] == [b"RIFF....WAVEfmt "] * 2
    first = seen[0]
    assert (first["model"], first["custom_llm_provider"]) == ("whisper", "azure")
    assert (first["prompt"], first["response_format"]) == ("names", "srt")
    assert first["num_retries"] == 0 and first["max_retries"] == 0
    assert "language" not in first


def test_tokens_are_read_from_a_token_usage(monkeypatch):
    usage = SimpleNamespace(type="tokens", input_tokens=5, output_tokens=7, total_tokens=12)
    _stub(monkeypatch, "transcription", SimpleNamespace(text="ok", usage=usage))

    transcript = create_llm_client(AZURE).transcribe(_audio(), model="gpt-4o-transcribe")

    assert transcript.usage == {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}
    assert transcript.model == "gpt-4o-transcribe"


def test_speech_sends_the_text_and_voice(monkeypatch, waits):
    seen = _stub(monkeypatch, "speech", _busy(), SimpleNamespace(content=b"MP3"))

    audio = create_llm_client(AZURE).speech("hei", voice="alloy", speed=1.2)

    assert audio == b"MP3" and waits == [1]
    call = seen[0]
    assert (call["model"], call["input"], call["voice"]) == ("tts", "hei", "alloy")
    assert (call["response_format"], call["speed"]) == ("mp3", 1.2)


def test_a_missing_model_is_named():
    config = {**AZURE, "transcription_model": "", "speech_model": ""}
    client = create_llm_client(config)

    with pytest.raises(ValueError, match="transcription_model"):
        client.transcribe(_audio())
    with pytest.raises(ValueError, match="speech_model"):
        client.speech("hei", voice="alloy")


def test_speech_without_a_voice_is_refused():
    with pytest.raises(ValueError, match="voice"):
        create_llm_client(AZURE).speech("hei")


def test_the_audio_models_come_from_the_environment(monkeypatch):
    from gaik.software_components.llm import get_llm_config

    monkeypatch.setenv("LITELLM_MODEL", "azure/gpt-4o")
    monkeypatch.setenv("LITELLM_TRANSCRIPTION_MODEL", "azure/whisper")
    monkeypatch.setenv("LITELLM_SPEECH_MODEL", "azure/tts")

    config = get_llm_config("litellm")

    assert (config["transcription_model"], config["speech_model"]) == ("azure/whisper", "azure/tts")


def test_a_plain_audio_model_without_litellm_provider_is_refused():
    """LiteLLM would send whisper-1 to OpenAI with the config's key."""
    client = create_llm_client(
        {"provider": "litellm", "model": "anthropic/claude-sonnet-5", "api_key": "k"}
    )

    with pytest.raises(ValueError, match="provider-prefixed transcription_model"):
        client.transcribe(_audio(), model="whisper-1")
    with pytest.raises(ValueError, match="provider-prefixed speech_model"):
        client.speech("hei", voice="alloy", model="gpt-4o-mini-tts")


VERTEX_CHAT = {
    "provider": "litellm",
    "model": "gemini-2.5-flash",
    "litellm_provider": "vertex_ai",
    "vertex_project": "proj",
    "vertex_location": "eu",
    "vertex_credentials": '{"private_key": "CONFIG-SECRET"}',
}
ANTHROPIC_CHAT = {
    "provider": "litellm",
    "model": "claude-haiku-5-5",
    "litellm_provider": "anthropic",
    "api_key": "CONFIG-SECRET",
}


@pytest.fixture
def requests_sent(monkeypatch):
    """Every HTTP request LiteLLM builds, answered without the network."""
    sent: list[httpx.Request] = []

    def send(self, request, **kwargs):
        sent.append(request)
        if request.url.path.endswith("/transcriptions"):
            return httpx.Response(200, json={"text": "hei"}, request=request)
        return httpx.Response(200, content=b"MP3", request=request)

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("AZURE_API_KEY", "env-azure")
    monkeypatch.setenv("AZURE_API_BASE", "https://env.openai.azure.com")
    monkeypatch.setenv("AZURE_API_VERSION", "2025-03-01-preview")
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai")
    monkeypatch.setattr(httpx.Client, "send", send)
    return sent


def _carries(request: httpx.Request, text: str) -> bool:
    # The headers' own values: their repr hides the authorization header.
    headers = " ".join(request.headers.values())
    return text in str(request.url) or text in headers or text.encode() in request.read()


@pytest.mark.parametrize(
    ("config", "audio_service", "host", "key"),
    [
        (VERTEX_CHAT, "azure", "env.openai.azure.com", "env-azure"),
        (ANTHROPIC_CHAT, "openai", "api.openai.com", "Bearer env-openai"),
        (AZURE, "openai", "api.openai.com", "Bearer env-openai"),
    ],
)
def test_an_audio_model_on_another_service_gets_none_of_the_configs_settings(
    requests_sent, config, audio_service, host, key
):
    """The request body, address and headers carry only the audio service's own."""
    model = "whisper" if audio_service == "azure" else "whisper-1"
    voice_model = "tts" if audio_service == "azure" else "tts-1"
    config = {
        **config,
        "transcription_model": f"{audio_service}/{model}",
        "speech_model": f"{audio_service}/{voice_model}",
    }
    client = create_llm_client(config)

    client.transcribe(_audio())
    client.speech("hei", voice="alloy")

    assert [request.url.host for request in requests_sent] == [host, host]
    for request in requests_sent:
        assert (request.headers.get("api-key") or request.headers.get("authorization")) == key
        for setting in ("CONFIG-SECRET", "proj", "res1"):
            assert not _carries(request, setting)


def test_an_audio_model_on_the_chat_models_service_keeps_its_settings(requests_sent):
    client = create_llm_client(AZURE)

    client.transcribe(_audio())

    (request,) = requests_sent
    assert (request.url.host, request.headers["api-key"]) == ("res1.openai.azure.com", "k")


def test_a_key_passed_with_the_call_is_sent(requests_sent):
    client = create_llm_client({**ANTHROPIC_CHAT, "transcription_model": "openai/whisper-1"})

    client.transcribe(_audio(), api_key="call-key")

    (request,) = requests_sent
    assert request.headers["authorization"] == "Bearer call-key"


def _embedding_reply(self, request, **kwargs):
    body = {
        "object": "list",
        "data": [{"object": "embedding", "index": 0, "embedding": [0.1]}],
        "model": "m",
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }
    return httpx.Response(200, json=body, request=request)


AZURE_PREFIXED_CHAT = {
    "provider": "litellm",
    "model": "azure/gpt-4o",
    "api_key": "CONFIG-SECRET",
    "base_url": "https://res1.openai.azure.com",
    "api_version": "2025-03-01-preview",
}


@pytest.mark.parametrize(
    ("config", "embedding_model"),
    [
        (ANTHROPIC_CHAT, "openai/text-embedding-3-small"),
        # A plain name without litellm_provider: the service LiteLLM picks, OpenAI.
        (AZURE_PREFIXED_CHAT, "text-embedding-3-small"),
    ],
)
def test_an_embedding_model_on_another_service_gets_none_of_the_configs_settings(
    monkeypatch, requests_sent, config, embedding_model
):
    sent: list[httpx.Request] = []
    monkeypatch.setattr(
        httpx.Client, "send", lambda self, r, **kw: sent.append(r) or _embedding_reply(self, r)
    )
    client = create_llm_client({**config, "embedding_model": embedding_model})

    client.embed(["hei"])

    (request,) = sent
    assert (request.url.host, request.headers["authorization"]) == (
        "api.openai.com",
        "Bearer env-openai",
    )
    assert not _carries(request, "CONFIG-SECRET")


def test_a_plain_embedding_model_on_the_chat_models_service_keeps_its_key(
    monkeypatch, requests_sent
):
    sent: list[httpx.Request] = []
    monkeypatch.setattr(
        httpx.Client, "send", lambda self, r, **kw: sent.append(r) or _embedding_reply(self, r)
    )
    config = {
        "provider": "litellm",
        "model": "openai/gpt-4o",
        "api_key": "config-openai",
        "embedding_model": "text-embedding-3-small",
    }

    create_llm_client(config).embed(["hei"])

    (request,) = sent
    assert request.headers["authorization"] == "Bearer config-openai"


@pytest.mark.parametrize("chat_model", ["azure/gpt-4o", "vertex_ai_beta/gemini-2.5-flash"])
def test_a_vertex_embedding_next_to_another_chat_service_keeps_its_region(monkeypatch, chat_model):
    sent: dict = {}

    def embedding(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.1]}], usage=None)

    monkeypatch.setattr(litellm_provider.litellm, "embedding", embedding)
    config = {
        "provider": "litellm",
        "model": chat_model,
        "api_key": "CONFIG-SECRET",
        "vertex_project": "proj",
        "vertex_location": "europe-north1",
        "vertex_credentials": "{}",
        "embedding_model": "vertex_ai/text-multilingual-embedding-002",
    }

    create_llm_client(config).embed(["hei"])

    assert (sent["vertex_project"], sent["vertex_location"], sent["vertex_credentials"]) == (
        "proj",
        "europe-north1",
        "{}",
    )
    assert "api_key" not in sent


@pytest.mark.parametrize("model", ["whisper-1", "anthropic/whisper-1"])
def test_a_service_named_with_the_call_gets_none_of_the_configs_settings(requests_sent, model):
    client = create_llm_client(ANTHROPIC_CHAT)

    client.transcribe(_audio(), model=model, custom_llm_provider="openai")

    (request,) = requests_sent
    assert (request.url.host, request.headers["authorization"]) == (
        "api.openai.com",
        "Bearer env-openai",
    )


@pytest.mark.parametrize("method", ["transcribe", "speech"])
def test_max_retries_passed_with_the_call_counts_gaiks_retries(monkeypatch, waits, method):
    name = "transcription" if method == "transcribe" else "speech"
    seen = _stub(monkeypatch, name, _busy(), _busy())
    client = create_llm_client(AZURE)

    with pytest.raises(litellm_provider.litellm.RateLimitError):
        if method == "transcribe":
            client.transcribe(_audio(), max_retries=1)
        else:
            client.speech("hei", voice="alloy", max_retries=1)

    assert len(seen) == 2 and all(call["max_retries"] == 0 for call in seen)


def test_audio_on_vertex_stays_in_the_named_location_or_is_refused(monkeypatch):
    """LiteLLM swaps a location its price list does not name for the model."""
    from litellm.llms.vertex_ai.vertex_llm_base import VertexBase

    heard, spoken = _stub(monkeypatch, "transcription"), _stub(monkeypatch, "speech")
    client = create_llm_client(VERTEX_CHAT)
    monkeypatch.setattr(VertexBase, "get_vertex_region", lambda location, model: "us-central1")

    with pytest.raises(ValueError, match="us-central1"):
        client.transcribe(_audio(), model="chirp")
    with pytest.raises(ValueError, match="us-central1"):
        client.speech("hei", voice="Kore", model="gemini-tts")
    with pytest.raises(ValueError, match="us-central1"):
        client.speech("hei", voice="Kore", model="vertex_ai_beta/gemini-tts")
    assert heard == spoken == []


@pytest.fixture
def embeddings_sent(monkeypatch, requests_sent):
    sent: list[httpx.Request] = []
    monkeypatch.setattr(
        httpx.Client, "send", lambda self, r, **kw: sent.append(r) or _embedding_reply(self, r)
    )
    return sent


@pytest.mark.parametrize("embedding", ["text-embedding-3-small", "openai/text-embedding-3-small"])
def test_an_embedding_through_a_litellm_proxy_stays_on_the_proxy(embeddings_sent, embedding):
    config = {
        "provider": "litellm",
        "model": "litellm_proxy/claude",
        "api_key": "proxy-key",
        "base_url": "https://proxy.example.org",
        "allowed_endpoint_hosts": ["proxy.example.org"],
        "embedding_model": embedding,
    }

    create_llm_client(config).embed(["hei"])

    (request,) = embeddings_sent
    assert (request.url.host, request.headers["authorization"]) == (
        "proxy.example.org",
        "Bearer proxy-key",
    )


@pytest.mark.parametrize(
    ("chat", "address", "embedding"),
    [
        ("ollama_chat/llama3", "https://ollama.example.org", "ollama/nomic-embed-text"),
        ("cohere_chat/command-r", None, "cohere/embed-english-v3.0"),
        ("mistral/mistral-large", "https://api.mistral.ai/v1", "mistral-embed"),
        # One Foundry resource serves Claude and the embedding deployment.
        ("azure_ai/claude", "https://res1.services.ai.azure.com", "azure/embedding"),
    ],
)
def test_a_service_under_a_second_name_keeps_the_configs_settings(
    monkeypatch, chat, address, embedding
):
    sent: dict = {}

    def embed(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.1]}], usage=None)

    monkeypatch.setattr(litellm_provider.litellm, "embedding", embed)
    config = {
        "provider": "litellm",
        "model": chat,
        "api_key": "k",
        "base_url": address,
        "allowed_endpoint_hosts": ["ollama.example.org", "api.mistral.ai"],
    }

    create_llm_client(config).embed(["hei"], model=embedding)

    assert (sent.get("api_key"), sent.get("api_base")) == ("k", address)


def test_a_foundry_key_without_its_address_stays_home(embeddings_sent):
    """LiteLLM would take the address from AZURE_API_BASE, another resource."""
    config = {"provider": "litellm", "model": "azure_ai/claude", "api_key": "CONFIG-SECRET"}

    create_llm_client(config).embed(["hei"], model="azure/embedding")

    (request,) = embeddings_sent
    assert not _carries(request, "CONFIG-SECRET")


def test_an_azure_name_litellm_sends_to_openai_does_not_take_the_key(requests_sent):
    config = {"provider": "litellm", "model": "azure/gpt-4o", "api_key": "CONFIG-SECRET"}

    create_llm_client(config).transcribe(_audio(), model="azure/voxtral-mini-transcribe-latest")

    (request,) = requests_sent
    assert not _carries(request, "CONFIG-SECRET")


def test_an_address_passed_with_the_call_gets_the_request(requests_sent, monkeypatch):
    client = create_llm_client({**AZURE, "embedding_model": "embedding"})
    own = {"base_url": "https://audio.openai.azure.com", "api_key": "audio-key"}

    client.transcribe(_audio(), **own)
    client.speech("hei", voice="alloy", **own)
    monkeypatch.setattr(
        httpx.Client,
        "send",
        lambda self, r, **kw: requests_sent.append(r) or _embedding_reply(self, r),
    )
    client.embed(["hei"], **own)

    assert [(r.url.host, r.headers["api-key"]) for r in requests_sent] == [
        ("audio.openai.azure.com", "audio-key")
    ] * 3


def test_a_named_file_is_sent_whole_again(monkeypatch, waits):
    reads: list[bytes] = []

    def transcription(**kwargs):
        reads.append(kwargs["file"][1].read())
        if len(reads) == 1:
            raise _busy()
        return SimpleNamespace(text="ok", usage=None)

    monkeypatch.setattr(litellm_provider.litellm, "transcription", transcription)

    create_llm_client(AZURE).transcribe(("clip.wav", _audio()))

    assert reads == [b"RIFF....WAVEfmt "] * 2


def test_a_stream_that_cannot_be_rewound_is_sent_once(monkeypatch, waits):
    class Stream(io.BytesIO):
        def seekable(self):
            return False

        def tell(self):
            raise io.UnsupportedOperation("tell")

    seen = _stub(monkeypatch, "transcription", _busy())

    with pytest.raises(litellm_provider.litellm.RateLimitError):
        create_llm_client(AZURE).transcribe(Stream(b"audio"))

    assert [call["read"] for call in seen] == [b"audio"]


def test_a_service_named_with_the_call_is_enough_for_a_plain_audio_model(requests_sent):
    client = create_llm_client(
        {"provider": "litellm", "model": "anthropic/claude-sonnet-5", "api_key": "k"}
    )

    client.transcribe(_audio(), model="whisper-1", custom_llm_provider="openai")

    (request,) = requests_sent
    assert request.headers["authorization"] == "Bearer env-openai"
