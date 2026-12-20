import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.core.db import SessionDep
from app.domains.auth.deps import CurrentUser, UserRateLimit
from app.domains.workspaces.schemas import (
    InviteAccept,
    InviteCandidate,
    InviteCreate,
    InviteRead,
    MemberRead,
    MemberUpdate,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.domains.workspaces.service import WorkspaceService

workspaces_router = APIRouter(tags=["workspaces"])


def get_workspace_service(session: SessionDep) -> WorkspaceService:
    return WorkspaceService(session)


WorkspaceServiceDep = Annotated[WorkspaceService, Depends(get_workspace_service)]


@workspaces_router.get("/workspaces", response_model=list[WorkspaceRead])
async def list_workspaces(user: CurrentUser, service: WorkspaceServiceDep) -> list[WorkspaceRead]:
    """Workspaces you belong to, with your role: your personal one first."""
    return await service.list_for_user(user)


@workspaces_router.post(
    "/workspaces", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED
)
async def create_workspace(
    data: WorkspaceCreate, user: CurrentUser, service: WorkspaceServiceDep
) -> WorkspaceRead:
    """A new workspace, owned by you."""
    return await service.create(user, data)


@workspaces_router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(
    workspace_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> WorkspaceRead:
    return await service.read(user, workspace_id)


@workspaces_router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: uuid.UUID, data: WorkspaceUpdate, user: CurrentUser, service: WorkspaceServiceDep
) -> WorkspaceRead:
    """Name, description, system prompt and default model. Admins and the owner."""
    return await service.update(user, workspace_id, data)


@workspaces_router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> None:
    """Owner only. Its conversations become plain chats; its files are purged later."""
    await service.delete(user, workspace_id)


@workspaces_router.get("/workspaces/{workspace_id}/members", response_model=list[MemberRead])
async def list_members(
    workspace_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> list[MemberRead]:
    return await service.list_members(user, workspace_id)


@workspaces_router.patch("/workspaces/{workspace_id}/members/{user_id}", response_model=MemberRead)
async def update_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    data: MemberUpdate,
    user: CurrentUser,
    service: WorkspaceServiceDep,
) -> MemberRead:
    """Change a role. Admins manage editors and viewers; only the owner manages admins."""
    return await service.update_member(user, workspace_id, user_id, data)


@workspaces_router.delete(
    "/workspaces/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_member(
    workspace_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> None:
    """Remove a member (admins), or leave (your own id)."""
    await service.remove_member(user, workspace_id, user_id)


@workspaces_router.get("/workspaces/{workspace_id}/invites", response_model=list[InviteRead])
async def list_invites(
    workspace_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> list[InviteRead]:
    """Invites not yet accepted or expired. Admins and the owner."""
    return await service.list_invites(user, workspace_id)


@workspaces_router.get(
    "/workspaces/{workspace_id}/invite-candidates",
    response_model=list[InviteCandidate],
    dependencies=[Depends(UserRateLimit("invite-search", limit=120, window=60))],
)
async def search_invitees(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    service: WorkspaceServiceDep,
    q: Annotated[str, Query(max_length=255, description="Part of a username, email or name")],
) -> list[InviteCandidate]:
    """Registered users to invite, best matches first (at most 8). Admins and the owner.

    Queries under 2 characters return nothing. An empty list means no user matched: the
    address can still be invited.
    """
    return await service.search_invitees(user, workspace_id, q)


@workspaces_router.post(
    "/workspaces/{workspace_id}/invites",
    response_model=InviteRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(UserRateLimit("workspace-invites", limit=30, window=3600))],
)
async def create_invite(
    workspace_id: uuid.UUID, data: InviteCreate, user: CurrentUser, service: WorkspaceServiceDep
) -> InviteRead:
    """Email an invitation link (sent by a Celery task). It replaces older ones to that address."""
    return await service.invite(user, workspace_id, data)


@workspaces_router.delete(
    "/workspaces/{workspace_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_invite(
    workspace_id: uuid.UUID, invite_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> None:
    await service.revoke_invite(user, workspace_id, invite_id)


@workspaces_router.post(
    "/invites/accept",
    response_model=WorkspaceRead,
    dependencies=[Depends(UserRateLimit("invite-accept", limit=20, window=600))],
)
async def accept_invite(
    data: InviteAccept, user: CurrentUser, service: WorkspaceServiceDep
) -> WorkspaceRead:
    """Join a workspace with the token from an invitation email sent to your address."""
    return await service.accept_invite(user, data.token)
