import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from wizard_api.session_state import (
    MAX_STEP,
    MIN_STEP,
    NOTICE_LATEST,
    NOTICE_WITHOUT_TEXT,
    RECORDING_NOT_ASKED,
    validate_gate_statuses,
    validate_step,
)


class SessionCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=255)
    title: str | None = Field(default=None, max_length=255)
    # No output_dir here on purpose: the server derives it from user_id and the
    # new session id. A caller-chosen path pointed one user's session at another
    # user's files (review K2).
    metadata: dict = Field(default_factory=dict)
    #: The user's answer to whether the session's data may be stored for AIOps.
    #: Left out, the session was not asked, and nothing of it is stored.
    aiops_recording: Literal["stored", "not_stored"] | None = None
    #: The version of the recording notice that answer was given to
    #: (``session_state.NOTICE_*``); it counts only with an answer.
    aiops_notice_version: int = Field(default=NOTICE_WITHOUT_TEXT, ge=1, le=NOTICE_LATEST)

    @field_validator("user_id")
    @classmethod
    def user_id_safe(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("user_id must not be blank")
        if ".." in value or "/" in value or "\\" in value:
            raise ValueError("user_id must not contain path segments")
        return value


class RecordingAnswer(BaseModel):
    """The user's answer to whether the session's data may be stored for AIOps."""

    aiops_recording: Literal["stored", "not_stored"]
    #: The version of the notice the user was shown when answering
    #: (``session_state.NOTICE_*``). A caller that names none answered the first
    #: notice, which said message text is not stored. A version later than the
    #: newest notice is refused: nobody was shown it.
    notice_version: int = Field(default=NOTICE_WITHOUT_TEXT, ge=1, le=NOTICE_LATEST)


class SessionUpdate(BaseModel):
    step: int | None = None
    gate_statuses: dict[str, str] | None = None
    metadata: dict | None = None

    @field_validator("step")
    @classmethod
    def step_in_range(cls, value: int | None) -> int | None:
        if value is not None:
            validate_step(value)
        return value

    @field_validator("gate_statuses")
    @classmethod
    def gates_valid(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is not None:
            validate_gate_statuses(value)
        return value


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: str
    step: int = Field(ge=MIN_STEP, le=MAX_STEP)
    gate_statuses: dict[str, str]
    metadata: dict
    output_dir: str
    active_version: int = Field(ge=1)
    aiops_recording: str = RECORDING_NOT_ASKED
    aiops_notice_version: int = NOTICE_WITHOUT_TEXT
    created_at: datetime
    updated_at: datetime


class SessionListResponse(BaseModel):
    sessions: list[SessionResponse]
