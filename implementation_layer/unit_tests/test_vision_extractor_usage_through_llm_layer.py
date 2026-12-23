"""The vision extractor's shared path reports the tokens and cost of its answer."""

from __future__ import annotations

from types import SimpleNamespace

import fitz
import pytest
from pydantic import BaseModel

pytest.importorskip("litellm")

from gaik.software_components.llm import litellm_provider  # noqa: E402
from gaik.software_components.vision_extractor import VisionExtractor  # noqa: E402


class Name(BaseModel):
    name: str


def _pdf(path):
    with fitz.open() as document:
        document.new_page().insert_text((72, 72), "Aino")
        document.save(path)


def test_the_answer_carries_its_tokens_and_cost(monkeypatch, tmp_path):
    def completion(**kwargs):
        usage = SimpleNamespace(
            model_dump=lambda: {
                "prompt_tokens": 1000,
                "completion_tokens": 20,
                "total_tokens": 1020,
            }
        )
        message = SimpleNamespace(content='{"name": "Aino"}', tool_calls=None)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=usage,
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
        )

    monkeypatch.setattr(litellm_provider.litellm, "completion", completion)
    path = tmp_path / "input.pdf"
    _pdf(path)
    config = {"provider": "litellm", "model": "gemini-2.5-flash", "litellm_provider": "gemini"}

    data, usage = VisionExtractor(api_config=config)._call_shared([path], "system", "user", Name)

    assert data == {"name": "Aino"}
    assert (usage.provider, usage.model) == ("litellm", "gemini-2.5-flash")
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (1000, 20, 1020)
    assert usage.cost_usd > 0 and usage.duration_s >= 0
