import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domains.users.schemas import Email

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
