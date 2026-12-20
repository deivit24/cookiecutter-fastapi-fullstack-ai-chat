import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.exceptions import BadRequest, Conflict, NotFound, PermissionDenied
from app.core.models import utcnow
from app.domains.chat.repository import ConversationRepository
from app.domains.documents.repository import DocumentRepository
from app.domains.llm.service import check_model
from app.domains.users.models import User
from app.domains.users.repository import UserRepository
from app.domains.workspaces.models import Workspace, WorkspaceInvite, WorkspaceMember, WorkspaceRole
from app.domains.workspaces.repository import (
    WorkspaceInviteRepository,
    WorkspaceMemberRepository,
    WorkspaceRepository,
)
from app.domains.workspaces.schemas import (
    InviteCandidate,
    InviteCreate,
    InviteRead,
    MemberRead,
    MemberUpdate,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.domains.workspaces.tasks import send_invite_email

PERSONAL_WORKSPACE_NAME = "Personal"
# Invite search: short queries would list everyone, and a few names are enough to pick from.
INVITE_SEARCH_MIN_LENGTH = 2
INVITE_SEARCH_LIMIT = 8


@dataclass(frozen=True)
class Access:
    """A member's view of a workspace: what `require_role` hands back."""

    workspace: Workspace
    role: WorkspaceRole


def personal_slug(user_id: uuid.UUID) -> str:
    return f"personal-{user_id.hex}"


def new_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:100] or "workspace"
    return f"{base}-{secrets.token_hex(3)}"


def hash_invite_token(token: str) -> str:
    """Invites store only this, so a leaked database holds no working links."""
    return hashlib.sha256(token.encode()).hexdigest()


def workspace_read(workspace: Workspace, role: str) -> WorkspaceRead:
    return WorkspaceRead.model_validate({**workspace.model_dump(), "role": role})


class WorkspaceService:
    """Workspaces, their members and invites. `require_role` is the one authorization check."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.workspaces = WorkspaceRepository(session)
        self.members = WorkspaceMemberRepository(session)
        self.invites = WorkspaceInviteRepository(session)

    # Authorization ---------------------------------------------------------------------

    async def require_role(
        self, user: User, workspace_id: uuid.UUID, min_role: WorkspaceRole
    ) -> Access:
        """The caller's access to a workspace, if their role is at least `min_role`.

        Non-members get a 404, as if the workspace didn't exist; members whose role is too
        low get a 403. Membership is read fresh on every call, so removal takes effect at once.
        """
        workspace = await self.workspaces.get(workspace_id)
        member = await self.members.get(workspace_id, user.id) if workspace else None
        if workspace is None or member is None:
            raise NotFound("Workspace not found")
        role = WorkspaceRole(member.role)
        if role.rank < min_role.rank:
            raise PermissionDenied(f"This needs the {min_role} role in this workspace")
        return Access(workspace, role)

    # Personal workspaces -----------------------------------------------------------------

    async def add_personal(self, user: User) -> Workspace:
        """Add (not commit) a new user's personal workspace, in the caller's transaction."""
        await self.session.flush()  # the user row first: the workspace points at it
        workspace = self.workspaces.add(
            Workspace(
                name=PERSONAL_WORKSPACE_NAME,
                slug=personal_slug(user.id),
                owner_id=user.id,
                is_personal=True,
            )
        )
        await self.session.flush()
        self.members.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
        )
        return workspace

    async def ensure_personal(self, user: User) -> Workspace:
        """The user's personal workspace, created if missing (CLI users, seed data)."""
        workspace = await self.workspaces.get_personal(user.id)
        if workspace is None:
            workspace = await self.add_personal(user)
            await self.session.commit()
        return workspace

    # Workspaces --------------------------------------------------------------------------

    async def list_for_user(self, user: User) -> list[WorkspaceRead]:
        rows = await self.workspaces.list_for_user(user.id)
        return [workspace_read(workspace, role) for workspace, role in rows]

    async def create(self, user: User, data: WorkspaceCreate) -> WorkspaceRead:
        workspace = self.workspaces.add(
            Workspace(
                name=data.name.strip(),
                slug=new_slug(data.name),
                description=data.description,
                owner_id=user.id,
            )
        )
        await self.session.flush()
        self.members.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
        )
        await self.session.commit()
        return workspace_read(workspace, WorkspaceRole.OWNER)

    async def read(self, user: User, workspace_id: uuid.UUID) -> WorkspaceRead:
        access = await self.require_role(user, workspace_id, WorkspaceRole.VIEWER)
        return workspace_read(access.workspace, access.role)

    async def update(
        self, user: User, workspace_id: uuid.UUID, data: WorkspaceUpdate
    ) -> WorkspaceRead:
        access = await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        changes = data.model_dump(exclude_unset=True)
        if changes.get("name") is None:
            changes.pop("name", None)  # required: null means "leave as is"
        else:
            changes["name"] = changes["name"].strip()
        if changes.get("default_model"):
            check_model(changes["default_model"])
        for name, value in changes.items():
            setattr(access.workspace, name, value)
        await self.session.commit()
        return workspace_read(access.workspace, access.role)

    async def delete(self, user: User, workspace_id: uuid.UUID) -> None:
        """Soft delete. Conversations become plain chats; files go in the nightly purge."""
        access = await self.require_role(user, workspace_id, WorkspaceRole.OWNER)
        if access.workspace.is_personal:
            raise BadRequest("Your personal workspace can't be deleted")
        now = utcnow()
        access.workspace.deleted_at = now
        await DocumentRepository(self.session).soft_delete_in_workspace(workspace_id, now)
        await ConversationRepository(self.session).detach_workspace(workspace_id)
        await self.session.commit()

    # Members -----------------------------------------------------------------------------

    async def list_members(self, user: User, workspace_id: uuid.UUID) -> list[MemberRead]:
        await self.require_role(user, workspace_id, WorkspaceRole.VIEWER)
        return [
            MemberRead(
                user_id=member.user_id,
                username=account.username,
                email=account.email,
                full_name=account.full_name,
                role=member.role,
                created_at=member.created_at,
            )
            for member, account in await self.members.list_with_users(workspace_id)
        ]

    async def update_member(
        self, user: User, workspace_id: uuid.UUID, member_id: uuid.UUID, data: MemberUpdate
    ) -> MemberRead:
        access = await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        member = await self._member(workspace_id, member_id)
        _check_can_manage(access, WorkspaceRole(member.role), WorkspaceRole(data.role))
        member.role = data.role
        await self.session.commit()
        return next(
            m for m in await self.list_members(user, workspace_id) if m.user_id == member_id
        )

    async def remove_member(
        self, user: User, workspace_id: uuid.UUID, member_id: uuid.UUID
    ) -> None:
        """Admins remove others; anyone but the owner may leave."""
        leaving = member_id == user.id
        access = await self.require_role(
            user, workspace_id, WorkspaceRole.VIEWER if leaving else WorkspaceRole.ADMIN
        )
        member = await self._member(workspace_id, member_id)
        if leaving and member.role == WorkspaceRole.OWNER:
            raise BadRequest("The owner can't leave their workspace")
        if not leaving:
            _check_can_manage(access, WorkspaceRole(member.role))
        await self.members.delete(member)
        await self.session.commit()

    async def _member(self, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMember:
        member = await self.members.get(workspace_id, user_id)
        if member is None:
            raise NotFound("Member not found")
        return member

    # Invites -----------------------------------------------------------------------------

    async def list_invites(self, user: User, workspace_id: uuid.UUID) -> list[InviteRead]:
        await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        pending = await self.invites.list_pending(workspace_id, utcnow())
        return [InviteRead.model_validate(invite) for invite in pending]

    async def search_invitees(
        self, user: User, workspace_id: uuid.UUID, query: str
    ) -> list[InviteCandidate]:
        """Registered users matching `query`, for the invite form. Admins and the owner.

        An empty list means nobody matched: the address can still be invited, and the email
        asks them to sign up.
        """
        await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        query = query.strip()
        if len(query) < INVITE_SEARCH_MIN_LENGTH:
            return []
        found = await UserRepository(self.session).search(query, INVITE_SEARCH_LIMIT)
        members = await self.members.user_ids_among(workspace_id, [u.id for u in found])
        return [
            InviteCandidate(
                user_id=account.id,
                username=account.username,
                email=account.email,
                full_name=account.full_name,
                is_member=account.id in members,
            )
            for account in found
        ]

    async def invite(self, user: User, workspace_id: uuid.UUID, data: InviteCreate) -> InviteRead:
        """Email a single-use link. Only its hash is stored; a new invite replaces older ones."""
        access = await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        _check_can_manage(access, WorkspaceRole(data.role))
        invitee = await UserRepository(self.session).get_by_email(data.email)
        if invitee and await self.members.get(workspace_id, invitee.id):
            raise Conflict(f"{data.email} is already a member")
        token = secrets.token_urlsafe(32)
        await self.invites.delete_pending_for_email(workspace_id, data.email)
        invite = self.invites.add(
            WorkspaceInvite(
                workspace_id=workspace_id,
                email=data.email,
                role=data.role,
                token_hash=hash_invite_token(token),
                invited_by=user.id,
                expires_at=utcnow() + timedelta(days=settings.WORKSPACE_INVITE_EXPIRE_DAYS),
            )
        )
        await self.session.commit()
        send_invite_email.delay(
            data.email, access.workspace.name, user.full_name or user.username, data.role, token
        )
        return InviteRead.model_validate(invite)

    async def revoke_invite(
        self, user: User, workspace_id: uuid.UUID, invite_id: uuid.UUID
    ) -> None:
        await self.require_role(user, workspace_id, WorkspaceRole.ADMIN)
        invite = await self.invites.get_in_workspace(workspace_id, invite_id)
        if invite is None or invite.accepted_at is not None:
            raise NotFound("Invite not found")
        await self.invites.delete(invite)
        await self.session.commit()

    async def accept_invite(self, user: User, token: str) -> WorkspaceRead:
        """Join with the invite's role. The link only works for the address it was sent to."""
        invite = await self.invites.get_by_token_hash(hash_invite_token(token))
        workspace = await self.workspaces.get(invite.workspace_id) if invite else None
        if (
            invite is None
            or workspace is None
            or invite.accepted_at is not None
            or invite.expires_at < utcnow()
        ):
            raise BadRequest("This invitation is invalid or has expired")
        if invite.email != user.email.lower():
            raise PermissionDenied(
                f"This invitation was sent to {invite.email}. Log in with that address to accept"
            )
        member = await self.members.get(workspace.id, user.id)
        if member is None:  # already a member: keep the role they have
            member = self.members.add(
                WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=invite.role)
            )
        invite.accepted_at = utcnow()
        await self.session.commit()
        return workspace_read(workspace, member.role)


def _check_can_manage(
    access: Access, target: WorkspaceRole, new_role: WorkspaceRole | None = None
) -> None:
    """The owner can't be changed, and only the owner manages admins."""
    if target == WorkspaceRole.OWNER:
        raise PermissionDenied("The owner's membership can't be changed")
    if access.role != WorkspaceRole.OWNER and WorkspaceRole.ADMIN in (target, new_role):
        raise PermissionDenied("Only the owner can manage admins")
