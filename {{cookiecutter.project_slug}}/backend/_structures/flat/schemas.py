"""Request / response bodies (Pydantic)."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field

Username = Annotated[
    str,
    Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$"),
    AfterValidator(str.lower),
]
Password = Annotated[str, Field(min_length=8, max_length=128)]
Email = Annotated[EmailStr, AfterValidator(str.lower)]


class UserCreate(BaseModel):
    username: Username
    email: Email
    password: Password
    full_name: str | None = Field(default=None, max_length=255)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    email: str
    full_name: str | None
    is_active: bool
    is_verified: bool
    is_superuser: bool
    created_at: datetime


class UserUpdateMe(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)


class UserAdminUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    is_verified: bool | None = None
    is_superuser: bool | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: Password


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenRequest(BaseModel):
    token: str


class EmailRequest(BaseModel):
    email: Email


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: Password


class ModelList(BaseModel):
    default: str
    models: list[str]


class LLMCheck(BaseModel):
    ok: bool
    model: str
    latency_ms: int
    error: str | None = None


class LLMHealth(BaseModel):
    status: Literal["ok", "error"]
    mode: Literal["proxy", "direct"]
    chat: LLMCheck
    embedding: LLMCheck


# Roles that can be given. There is one owner, set when the workspace is created.
AssignableRole = Literal["admin", "editor", "viewer"]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)


class WorkspaceUpdate(BaseModel):
    """Only the fields that are sent change. Null clears the optional ones."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    default_model: str | None = Field(default=None, max_length=255)
    system_prompt: str | None = Field(default=None, max_length=20_000)


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    owner_id: uuid.UUID
    is_personal: bool
    default_model: str | None
    system_prompt: str | None
    role: str  # the caller's role
    created_at: datetime
    updated_at: datetime


class MemberRead(BaseModel):
    user_id: uuid.UUID
    username: str
    email: str
    full_name: str | None
    role: str
    created_at: datetime


class MemberUpdate(BaseModel):
    role: AssignableRole


class InviteCreate(BaseModel):
    email: Email
    role: AssignableRole = "viewer"


class InviteCandidate(BaseModel):
    """A registered user who matches an invite search."""

    user_id: uuid.UUID
    username: str
    email: str
    full_name: str | None
    is_member: bool  # already in the workspace: no need to invite


class InviteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: str
    invited_by: uuid.UUID | None
    expires_at: datetime
    created_at: datetime


class InviteAccept(BaseModel):
    token: str = Field(min_length=1, max_length=200)


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{64}$"), AfterValidator(str.lower)]


class DocumentUploadInit(BaseModel):
    """What the browser knows about a file before it uploads it straight to storage."""

    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)
    content_type: str = Field(default="", max_length=255)  # browsers often send ""
    sha256: Sha256  # of the whole file, hex: the same file is kept once per workspace


class Progress(BaseModel):
    """Where ingestion is, while a document is `processing`."""

    stage: str  # extracting, embedding, saving, retrying
    done: int
    total: int


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    status: str
    error: str | None
    page_count: int | None
    token_count: int | None
    chunk_count: int
    embedding_model: str | None
    created_at: datetime
    updated_at: datetime
    progress: Progress | None = None


class DocumentDetail(DocumentRead):
    download_url: str | None  # presigned GET, None until the file is uploaded


class UploadTarget(BaseModel):
    """POST multipart/form-data to `url`: every one of `fields`, then the file as `file`."""

    url: str
    fields: dict[str, str]


class DocumentUpload(BaseModel):
    document: DocumentRead
    upload: UploadTarget


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ordinal: int
    content: str
    token_count: int
    metadata: dict[str, Any] = Field(validation_alias="meta")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    k: int | None = Field(default=None, ge=1, le=50)  # None = RAG_TOP_K


class SearchHit(BaseModel):
    """A retrieved passage. `score` is the cosine similarity, or the RRF score when hybrid."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    page: int | None
    page_end: int | None
    headings: list[str]
    content: str
    score: float


Temperature = Annotated[float, Field(ge=0, le=2)]


class ConversationCreate(BaseModel):
    workspace_id: uuid.UUID | None = None  # you must be a member; None = a plain chat
    model: str | None = Field(default=None, max_length=255)  # None = LLM_CHAT_MODEL
    system_prompt: str | None = Field(default=None, max_length=20_000)
    temperature: Temperature | None = None


class ConversationUpdate(BaseModel):
    """Only the fields that are sent change."""

    title: str | None = Field(default=None, max_length=255)
    workspace_id: uuid.UUID | None = None  # null detaches the conversation
    pinned: bool | None = None
    archived: bool | None = None
    model: str | None = Field(default=None, max_length=255)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    temperature: Temperature | None = None


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID | None
    title: str | None
    model: str
    system_prompt: str | None
    temperature: float | None
    pinned: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime


class Citation(BaseModel):
    """A passage a reply was given; `n` is the number it is cited by, as in [1]."""

    n: int
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    page: int | None
    score: float


class FeedbackCreate(BaseModel):
    rating: Literal[-1, 1]  # thumbs down, thumbs up
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message_id: uuid.UUID
    rating: int
    comment: str | None
    updated_at: datetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # The message it follows: a reply's question, or the reply a question answers to. Siblings
    # (same parent) are edits or regenerations; None is the start of the conversation.
    parent_id: uuid.UUID | None
    role: str
    content: str
    status: str
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: float | None
    latency_ms: int | None
    error: str | None
    citations: list[Citation] | None  # None: no retrieval ran for this reply
    # Set when the knowledge base couldn't be searched, so the reply was written without it.
    retrieval_error: str | None
    created_at: datetime
    feedback: FeedbackRead | None = None  # yours


class ConversationDetail(ConversationRead):
    # Every branch, oldest first. The current branch ends at the newest message: walk
    # `parent_id` up from it (the UI keeps its own choice when you switch branches).
    messages: list[MessageRead]


class ExportFormat(StrEnum):
    MARKDOWN = "md"
    JSON = "json"


class ConversationExport(BaseModel):
    """`GET /conversations/{id}/export?format=json`: one branch, oldest first."""

    conversation: ConversationRead
    messages: list[MessageRead]
    exported_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    # The reply this message follows. Leave it out to continue from the newest message; send
    # an older reply to branch from it (editing a question), or null to start a new root.
    parent_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=255)  # None = the conversation's model
    # Search the conversation's workspace for context. Ignored without a workspace.
    use_kb: bool = True


class RegenerateRequest(BaseModel):
    model: str | None = Field(default=None, max_length=255)  # None = the conversation's model
    use_kb: bool = True
