"""Error messages that tell the user what failed without the exception's own text.

An exception's message can carry provider response bodies, file paths, host names or
library internals. The user gets a short message with an error id; the exception goes
to the server log under the same id, so the two can be matched.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterator

logger = logging.getLogger("demo_api.errors")

# A component's own ValueError explains the input it could not use ("broken.pdf: PDF has
# no text layer"), so the report demos show it, cut to this length.
_COMPONENT_MESSAGE_MAX = 300

# What a model provider answers when it is over a rate limit or out of capacity: 429
# (Vertex AI's RESOURCE_EXHAUSTED among them), 503 and Anthropic's 529.
_BUSY_STATUSES = frozenset({429, 503, 529})
# The status a provider error's text begins with: Vertex AI's "429 RESOURCE_EXHAUSTED.
# {...}" and "503 UNAVAILABLE. {...}", the OpenAI and Anthropic SDKs' "Error code: 429 -
# {...}".
_STATUS_TEXT = re.compile(r"(?:Error code: )?([1-5]\d\d)\b")


UNREADABLE_PDF = "The PDF could not be opened. It may be damaged: save it again and upload it."


def _chain(exc: BaseException | None) -> Iterator[BaseException]:
    """``exc`` and what it was raised from, each once."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        yield exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__


def is_unreadable_pdf(exc: BaseException | None) -> bool:
    """True when ``exc``, or what it was raised from, is PyMuPDF failing to open a file."""
    return any(type(e).__name__ in {"FileDataError", "EmptyFileError"} for e in _chain(exc))


class ProviderTextError(RuntimeError):
    """A model provider's error that a component kept only as text (gaik's
    DocumentClassifier). The HTTP status the text begins with is its ``status_code``,
    or None."""

    def __init__(self, text: str):
        super().__init__(text)
        match = _STATUS_TEXT.match(text.strip())
        self.status_code = int(match.group(1)) if match else None


def _provider_status(exc: BaseException) -> int | None:
    """The HTTP status a model provider SDK's error carries, or None for any other
    error: a crawled site's or a storage service's status is not a model's."""
    if isinstance(exc, ProviderTextError):
        return exc.status_code
    module = type(exc).__module__
    status = None
    if module.split(".")[0] in {"openai", "anthropic", "litellm"}:
        status = getattr(exc, "status_code", None)
    elif module.startswith("google."):
        # Google Gen AI keeps it as ``code``, google-api-core as an int ``code`` too.
        status = getattr(exc, "code", None)
    return int(status) if isinstance(status, int) and not isinstance(status, bool) else None


def is_provider_busy(exc: BaseException | None) -> bool:
    """True when ``exc``, or what it was raised from, is a model provider refusing a
    request as over its rate limit or out of capacity (429, 503 or 529)."""
    return any(_provider_status(e) in _BUSY_STATUSES for e in _chain(exc))


def error_status(exc: BaseException) -> int:
    """422 for a file the user has to replace, 503 for a model provider that is over
    its limit or out of capacity, 500 for anything else."""
    if is_unreadable_pdf(exc):
        return 422
    return 503 if is_provider_busy(exc) else 500


def public_error(exc: BaseException, what: str = "The request") -> str:
    """Log ``exc`` with a new error id and return a message that names only the id.

    A model provider that refused the request as busy is named as such, with the model.
    """
    from .model_settings import busy_model_detail, request_model_settings

    error_id = uuid.uuid4().hex[:12]
    if request_model_settings() is not None:
        # On the user's own key the log keeps only the type (see the credential
        # filter in model_settings.py), so the id goes in a record without exc_info.
        logger.error("error id %s: %s failed (%s)", error_id, what, type(exc).__name__)
    else:
        logger.error(
            "error id %s: %s failed",
            error_id,
            what,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    if is_provider_busy(exc):
        return f"{busy_model_detail()} (error id {error_id})"
    return (
        f"{what} failed on the server (error id {error_id}). "
        "Try again, or send the error id to the GAIK team."
    )


def error_detail(exc: BaseException, what: str = "The request") -> str:
    """Like ``public_error``, but an HTTPException raised on purpose keeps its detail."""
    from fastapi import HTTPException

    if isinstance(exc, HTTPException):
        return str(exc.detail)
    return public_error(exc, what)


def component_error(exc: BaseException, what: str = "The request") -> str:
    """Like ``error_detail``, but a component's own ValueError message is shown.

    Only ``ValueError`` itself: its subclasses (a pydantic ValidationError, say) can
    quote model output or other internals, so they get an error id like the rest. A
    ValueError raised from a busy provider's error quotes the provider: it gets the
    busy message instead.
    """
    if type(exc) is ValueError and not is_provider_busy(exc):
        return str(exc)[:_COMPONENT_MESSAGE_MAX]
    return error_detail(exc, what)
