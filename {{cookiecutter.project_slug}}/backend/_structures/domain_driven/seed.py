"""Demo data for local development. Safe to run repeatedly.

There is a demo user with a demo workspace, and `SEED_USER_COUNT` more users (all with the
demo password) to invite, search for and fill member lists with. Three of them are members of
the demo workspace.

The demo document goes through the real pipeline: it is uploaded, then the ingest worker
parses, chunks and embeds it. Nothing here calls the LLM, so seeding works without one; if
the LLM can't be reached, the document ends as `failed` with the reason, and can be reindexed.
"""

import contextlib
import io
from itertools import islice, product

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.exceptions import Conflict
from app.core.security import hash_password
from app.domains.documents.service import DocumentService
from app.domains.users.models import User
from app.domains.users.repository import UserRepository
from app.domains.workspaces.models import Workspace, WorkspaceMember, WorkspaceRole
from app.domains.workspaces.repository import WorkspaceMemberRepository, WorkspaceRepository
from app.domains.workspaces.service import WorkspaceService

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo-password"
DEMO_WORKSPACE_SLUG = "demo"
DEMO_DOCUMENT_NAME = "getting-started.md"
SEED_USER_COUNT = 100
# Every first name with every last name: 10 x 10 people, e.g. ava.chen <ava.chen@example.com>.
FIRST_NAMES = ("Ava", "Ben", "Chloe", "Diego", "Emma", "Farid", "Grace", "Hiro", "Isla", "Jonas")
LAST_NAMES = (
    "Chen",
    "Garcia",
    "Kowalski",
    "Martin",
    "Nguyen",
    "Okafor",
    "Patel",
    "Rossi",
    "Silva",
    "Smith",
)
# Seeded users who join the demo workspace, so its member list isn't just you.
DEMO_MEMBERS = {
    "ava.chen": WorkspaceRole.ADMIN,
    "ben.garcia": WorkspaceRole.EDITOR,
    "chloe.kowalski": WorkspaceRole.VIEWER,
}
DEMO_DOCUMENT = """# Getting started

This demo workspace holds one small document, so the knowledge base has something in it.

## Uploading documents

Open the workspace, then drop PDF, Word, Markdown, text, CSV or HTML files on the Documents
tab. Each file is parsed, split into chunks and embedded by the ingest worker. Its status
moves from queued to processing to ready.

## When a document fails

A failed document shows why. The usual reasons are a file that can't be read, or an LLM
endpoint that can't be reached. Fix the cause, then reindex the document.
"""


async def seed_database(session: AsyncSession) -> None:
    user = await _demo_user(session)
    await WorkspaceService(session).ensure_personal(user)
    workspace = await _demo_workspace(session, user)
    await seed_users(session)
    await _demo_members(session, workspace)
    with contextlib.suppress(Conflict):  # seeded before: the same file is only kept once
        await DocumentService(session).upload_file(
            user,
            workspace.id,
            filename=DEMO_DOCUMENT_NAME,
            content_type="text/markdown",
            file=io.BytesIO(DEMO_DOCUMENT.encode()),
        )


def seed_people(count: int = SEED_USER_COUNT) -> list[tuple[str, str]]:
    """(username, full name) for `count` made-up people, always the same ones."""
    pairs = islice(product(FIRST_NAMES, LAST_NAMES), count)
    return [(f"{first}.{last}".lower(), f"{first} {last}") for first, last in pairs]


async def seed_users(session: AsyncSession, count: int = SEED_USER_COUNT) -> int:
    """Add the seeded users that don't exist yet, each with a personal workspace.

    Returns how many were added. They share one password hash: hashing is slow on purpose,
    and this runs on every `make dev`.
    """
    users = UserRepository(session)
    people = seed_people(count)
    existing = await users.usernames_among([username for username, _ in people])
    missing = [(username, name) for username, name in people if username not in existing]
    if not missing:
        return 0
    hashed_password = hash_password(DEMO_PASSWORD)
    workspaces = WorkspaceService(session)
    for username, full_name in missing:
        user = users.add(
            User(
                username=username,
                email=f"{username}@example.com",
                full_name=full_name,
                hashed_password=hashed_password,
                is_verified=True,
            )
        )
        await workspaces.add_personal(user)
    await session.commit()
    return len(missing)


async def _demo_members(session: AsyncSession, workspace: Workspace) -> None:
    users = UserRepository(session)
    members = WorkspaceMemberRepository(session)
    for username, role in DEMO_MEMBERS.items():
        user = await users.get_by_username(username)
        if user and await members.get(workspace.id, user.id) is None:
            members.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role))
    await session.commit()


async def _demo_user(session: AsyncSession) -> User:
    users = UserRepository(session)
    user = await users.get_by_username(DEMO_USERNAME)
    if user is None:
        user = users.add(
            User(
                username=DEMO_USERNAME,
                email=f"{DEMO_USERNAME}@example.com",
                full_name="Demo User",
                hashed_password=hash_password(DEMO_PASSWORD),
                is_verified=True,
            )
        )
        await session.commit()
    return user


async def _demo_workspace(session: AsyncSession, owner: User) -> Workspace:
    workspaces = WorkspaceRepository(session)
    workspace = await workspaces.get_by_slug(DEMO_WORKSPACE_SLUG)
    if workspace is None:
        workspace = workspaces.add(
            Workspace(
                name="Demo workspace",
                slug=DEMO_WORKSPACE_SLUG,
                description="A sample knowledge base with one document.",
                owner_id=owner.id,
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.OWNER)
        )
        await session.commit()
    return workspace
