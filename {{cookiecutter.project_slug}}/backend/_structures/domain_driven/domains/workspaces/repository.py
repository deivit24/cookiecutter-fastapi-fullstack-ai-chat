import uuid
from datetime import datetime

from sqlmodel import col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.domains.users.models import User
from app.domains.workspaces.models import Workspace, WorkspaceInvite, WorkspaceMember


class WorkspaceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, workspace_id: uuid.UUID) -> Workspace | None:
        """The workspace, unless it was deleted."""
        result = await self.session.exec(
            select(Workspace).where(
                Workspace.id == workspace_id, col(Workspace.deleted_at).is_(None)
            )
        )
        return result.first()

    async def get_by_slug(self, slug: str) -> Workspace | None:
        result = await self.session.exec(
            select(Workspace).where(Workspace.slug == slug, col(Workspace.deleted_at).is_(None))
        )
        return result.first()

    async def get_personal(self, owner_id: uuid.UUID) -> Workspace | None:
        result = await self.session.exec(
            select(Workspace).where(
                Workspace.owner_id == owner_id, col(Workspace.is_personal).is_(True)
            )
        )
        return result.first()

    async def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Workspace, str]]:
        """The workspaces `user_id` belongs to, with their role: personal first, then by name."""
        result = await self.session.exec(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, col(WorkspaceMember.workspace_id) == Workspace.id)
            .where(WorkspaceMember.user_id == user_id, col(Workspace.deleted_at).is_(None))
            .order_by(col(Workspace.is_personal).desc(), col(Workspace.name))
        )
        return list(result.all())

    async def deleted_before(self, cutoff: datetime) -> list[Workspace]:
        result = await self.session.exec(
            select(Workspace).where(col(Workspace.deleted_at) < cutoff)
        )
        return list(result.all())

    def add(self, workspace: Workspace) -> Workspace:
        self.session.add(workspace)
        return workspace

    async def delete(self, workspace: Workspace) -> None:
        """Hard delete: members, invites and documents go with it (ON DELETE CASCADE)."""
        await self.session.delete(workspace)


class WorkspaceMemberRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMember | None:
        return await self.session.get(WorkspaceMember, (workspace_id, user_id))

    async def user_ids_among(
        self, workspace_id: uuid.UUID, user_ids: list[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of `user_ids` are members of the workspace."""
        if not user_ids:
            return set()
        result = await self.session.exec(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                col(WorkspaceMember.user_id).in_(user_ids),
            )
        )
        return set(result.all())

    async def list_with_users(self, workspace_id: uuid.UUID) -> list[tuple[WorkspaceMember, User]]:
        result = await self.session.exec(
            select(WorkspaceMember, User)
            .join(User, col(User.id) == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(col(WorkspaceMember.created_at))
        )
        return list(result.all())

    def add(self, member: WorkspaceMember) -> WorkspaceMember:
        self.session.add(member)
        return member

    async def delete(self, member: WorkspaceMember) -> None:
        await self.session.delete(member)


class WorkspaceInviteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_token_hash(self, token_hash: str) -> WorkspaceInvite | None:
        result = await self.session.exec(
            select(WorkspaceInvite).where(WorkspaceInvite.token_hash == token_hash)
        )
        return result.first()

    async def get_in_workspace(
        self, workspace_id: uuid.UUID, invite_id: uuid.UUID
    ) -> WorkspaceInvite | None:
        result = await self.session.exec(
            select(WorkspaceInvite).where(
                WorkspaceInvite.id == invite_id, WorkspaceInvite.workspace_id == workspace_id
            )
        )
        return result.first()

    async def list_pending(self, workspace_id: uuid.UUID, now: datetime) -> list[WorkspaceInvite]:
        result = await self.session.exec(
            select(WorkspaceInvite)
            .where(
                WorkspaceInvite.workspace_id == workspace_id,
                col(WorkspaceInvite.accepted_at).is_(None),
                col(WorkspaceInvite.expires_at) > now,
            )
            .order_by(col(WorkspaceInvite.created_at).desc())
        )
        return list(result.all())

    async def delete_pending_for_email(self, workspace_id: uuid.UUID, email: str) -> None:
        """Drop earlier unanswered invites, so only the newest link works."""
        await self.session.exec(
            delete(WorkspaceInvite).where(
                col(WorkspaceInvite.workspace_id) == workspace_id,
                col(WorkspaceInvite.email) == email,
                col(WorkspaceInvite.accepted_at).is_(None),
            )
        )

    def add(self, invite: WorkspaceInvite) -> WorkspaceInvite:
        self.session.add(invite)
        return invite

    async def delete(self, invite: WorkspaceInvite) -> None:
        await self.session.delete(invite)
