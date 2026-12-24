"""What requests and answers look like."""

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from engine.stego import Mode
from service.db.models import LABEL_LENGTH, CampaignStatus, JobStatus, JobType


class Answer(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")  # A misspelled field should not be ignored.


class ErrorDetail(BaseModel):
    code: str = Field(description="Stays the same, so programs can rely on it.")
    message: str = Field(description="For people. It may change.")


class ErrorAnswer(BaseModel):
    """Every error looks like this."""

    error: ErrorDetail


class Page[T](Answer):
    items: list[T]
    next_cursor: str | None = Field(
        description="Pass this as `cursor` to get the next page. It is null on the last one."
    )


Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LABEL_LENGTH)
]


# Accounts


class Credentials(Request):
    email: Annotated[EmailStr, AfterValidator(str.lower)]
    password: SecretStr = Field(max_length=1000)


class UserAnswer(Answer):
    id: UUID
    email: str
    created_at: datetime


class TokenAnswer(Answer):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - the name of a scheme
    expires_in: int = Field(description="Seconds until you have to log in again.")


class ApiKeyRequest(Request):
    name: Label = Field(description="Helps you remember what the key is for.")


class ApiKeyAnswer(Answer):
    id: UUID
    name: str
    prefix: str = Field(description="The start of the key, to recognise it.")
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class NewApiKeyAnswer(ApiKeyAnswer):
    key: str = Field(description="The key itself. It is shown only this once.")


class AuditLogAnswer(Answer):
    id: int
    action: str
    target_type: str | None
    target_id: UUID | None
    ip: str | None
    created_at: datetime


# Files and jobs


class FileAnswer(Answer):
    id: UUID
    mime_type: str
    size_bytes: int
    width: int
    height: int
    sha256: str
    created_at: datetime
    expires_at: datetime | None = Field(
        description="When the file is deleted. Null if it belongs to a campaign."
    )


class FileRequest(Request):
    file_id: UUID


class EmbedRequest(FileRequest):
    password: SecretStr = Field(max_length=1000, description="At least 12 characters.")
    message: SecretStr | None = Field(None, description="The text to hide.")
    message_base64: SecretStr | None = Field(None, description="Or any other data, as Base64.")
    mode: Mode = Field(
        Mode.SECRET,
        description="`secret` is hardest to notice, `robust` survives recompression, and `plain` "
        "holds the most but is easy to detect. PNG files only know `secret`.",
    )

    @model_validator(mode="after")
    def _has_one_message(self) -> Self:
        if (self.message is None) == (self.message_base64 is None):
            raise ValueError("Send either message or message_base64.")
        return self


class ExtractRequest(FileRequest):
    password: SecretStr = Field(max_length=1000)


class JobAnswer(Answer):
    id: UUID
    type: JobType
    status: JobStatus
    result: dict[str, Any] | None = Field(description="Filled in when the status is `done`.")
    error: ErrorDetail | None = Field(description="Filled in when the status is `failed`.")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


# Campaigns


class CampaignRequest(Request):
    name: Label = Field(description="For example the title of the document.")
    file_id: UUID = Field(description="The original image, as JPEG or PNG.")
    recipients: list[Label] = Field(
        min_length=1,
        max_length=100,
        description="Who gets a copy. Any text that you will recognise is fine.",
        examples=[["Finance team, Amit", "Law firm"]],
    )

    @field_validator("recipients")
    @classmethod
    def _are_different(cls, labels: list[str]) -> list[str]:
        if len(set(labels)) < len(labels):
            raise ValueError("Every recipient needs a different label.")
        return labels


class CampaignSummary(Answer):
    id: UUID
    name: str
    status: CampaignStatus
    created_at: datetime


class RecipientAnswer(Answer):
    id: UUID
    label: str
    marked_file_id: UUID | None = Field(
        description="Their copy. Null before it is made and after it has expired."
    )


class CampaignAnswer(CampaignSummary):
    recipients: list[RecipientAnswer]


class NewCampaignAnswer(CampaignAnswer):
    job_id: UUID = Field(description="The job that makes the copies.")


class TraceAnswer(Answer):
    id: UUID
    suspect_sha256: str = Field(description="Which file was traced, as SHA-256 of its content.")
    details: dict[str, Any] = Field(description="The same as the result of the job.")
    created_at: datetime


Json = dict[str, Any]
