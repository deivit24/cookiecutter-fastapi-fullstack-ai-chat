"""Data access: the only module that builds SQL queries."""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Float, Text, bindparam, case, cast, literal_column, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlmodel import col, delete, func, or_, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import (
    EMBEDDING_TYPE,
    Conversation,
    Document,
    DocumentChunk,
    DocumentStatus,
    Message,
    MessageFeedback,
    MessageStatus,
    RefreshToken,
    User,
    Workspace,
    WorkspaceInvite,
    WorkspaceMember,
    document_chunks_tsv,
)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        result = await self.session.exec(select(User).where(User.email == email.lower()))
        return result.first()

    async def get_by_username(self, username: str) -> User | None:
        result = await self.session.exec(select(User).where(User.username == username.lower()))
        return result.first()

    async def usernames_among(self, usernames: list[str]) -> set[str]:
        """Which of `usernames` are taken."""
        if not usernames:
            return set()
        result = await self.session.exec(
            select(User.username).where(col(User.username).in_(usernames))
        )
        return set(result.all())

    async def get_by_login(self, login: str) -> User | None:
        """Look a user up by username *or* email."""
        login = login.lower()
        result = await self.session.exec(
            select(User).where(or_(User.username == login, User.email == login))
        )
        return result.first()

    async def search(self, query: str, limit: int) -> list[User]:
        """Active users whose username, email or name contains `query` (case-insensitive).

        Best matches first: an exact username or email, then those that start with `query`.
        """
        query = query.lower()
        username, email = col(User.username), col(User.email)
        rank = case(
            (or_(username == query, email == query), 0),
            (
                or_(
                    username.startswith(query, autoescape=True),
                    email.startswith(query, autoescape=True),
                ),
                1,
            ),
            else_=2,
        )
        result = await self.session.exec(
            select(User)
            .where(
                col(User.is_active).is_(True),
                or_(
                    username.contains(query, autoescape=True),
                    email.contains(query, autoescape=True),
                    col(User.full_name).icontains(query, autoescape=True),
                ),
            )
            .order_by(rank, username)
            .limit(limit)
        )
        return list(result.all())

    async def list_page(self, limit: int, offset: int) -> tuple[list[User], int]:
        total = (await self.session.exec(select(func.count()).select_from(User))).one()
        rows = await self.session.exec(
            select(User).order_by(col(User.created_at)).limit(limit).offset(offset)
        )
        return list(rows.all()), total

    def add(self, user: User) -> User:
        self.session.add(user)
        return user


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, jti: str) -> RefreshToken | None:
        return await self.session.get(RefreshToken, jti)

    def add(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        return token

    async def revoke_all_for_user(self, user_id: uuid.UUID) -> None:
        await self.session.exec(
            update(RefreshToken)
            .where(col(RefreshToken.user_id) == user_id, col(RefreshToken.revoked_at).is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    async def purge_expired(self) -> int:
        now = datetime.now(UTC)
        result = await self.session.exec(
            delete(RefreshToken).where(
                or_(col(RefreshToken.expires_at) < now, col(RefreshToken.revoked_at).is_not(None))
            )
        )
        return result.rowcount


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


# Statuses an ingest task may (re)start from: a retry finds its own `processing`.
INGESTIBLE = (DocumentStatus.QUEUED, DocumentStatus.PROCESSING)
# Statuses a reindex of a whole workspace starts again from.
REQUEUEABLE = (DocumentStatus.READY, DocumentStatus.FAILED)


def _embedded_differently(model: str, dimensions: int) -> ColumnElement[bool]:
    return or_(
        col(Document.embedding_model).is_distinct_from(model),
        col(Document.embedding_dimensions).is_distinct_from(dimensions),
    )


class DocumentRepository:
    """Every query here skips soft-deleted documents unless its name says otherwise."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, document_id: uuid.UUID) -> Document | None:
        result = await self.session.exec(
            select(Document).where(Document.id == document_id, col(Document.deleted_at).is_(None))
        )
        return result.first()

    async def get_including_deleted(self, document_id: uuid.UUID) -> Document | None:
        return await self.session.get(Document, document_id)

    async def get_by_sha256(self, workspace_id: uuid.UUID, sha256: str) -> Document | None:
        result = await self.session.exec(
            select(Document).where(
                Document.workspace_id == workspace_id,
                Document.sha256 == sha256,
                col(Document.deleted_at).is_(None),
            )
        )
        return result.first()

    async def list_for_workspace(
        self, workspace_id: uuid.UUID, status: str | None = None
    ) -> list[Document]:
        """Newest first."""
        query = select(Document).where(
            Document.workspace_id == workspace_id, col(Document.deleted_at).is_(None)
        )
        if status:
            query = query.where(Document.status == status)
        result = await self.session.exec(query.order_by(col(Document.created_at).desc()))
        return list(result.all())

    async def lock(self, document_id: uuid.UUID) -> Document | None:
        """The document, row-locked until the transaction ends (None if gone or deleted)."""
        result = await self.session.exec(
            select(Document)
            .where(Document.id == document_id, col(Document.deleted_at).is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.first()

    async def claim(self, document_id: uuid.UUID) -> bool:
        """Mark a queued document `processing`. False if it isn't waiting to be ingested."""
        result = await self.session.exec(
            update(Document)
            .where(
                col(Document.id) == document_id,
                col(Document.status).in_(INGESTIBLE),
                col(Document.deleted_at).is_(None),
            )
            .values(status=DocumentStatus.PROCESSING, error=None)
        )
        return result.rowcount == 1

    async def fail(self, document_id: uuid.UUID, error: str) -> None:
        await self.session.exec(
            update(Document)
            .where(col(Document.id) == document_id, col(Document.deleted_at).is_(None))
            .values(status=DocumentStatus.FAILED, error=error)
        )

    async def soft_delete_in_workspace(self, workspace_id: uuid.UUID, now: datetime) -> None:
        await self.session.exec(
            update(Document)
            .where(col(Document.workspace_id) == workspace_id, col(Document.deleted_at).is_(None))
            .values(deleted_at=now)
        )

    async def fail_processing_before(self, cutoff: datetime, error: str) -> int:
        result = await self.session.exec(
            update(Document)
            .where(
                col(Document.status) == DocumentStatus.PROCESSING,
                col(Document.updated_at) < cutoff,
                col(Document.deleted_at).is_(None),
            )
            .values(status=DocumentStatus.FAILED, error=error)
        )
        return result.rowcount

    async def queued_before(self, cutoff: datetime) -> list[uuid.UUID]:
        result = await self.session.exec(
            select(Document.id).where(
                Document.status == DocumentStatus.QUEUED,
                col(Document.updated_at) < cutoff,
                col(Document.deleted_at).is_(None),
            )
        )
        return list(result.all())

    async def purgeable_including_deleted(
        self, deleted_before: datetime, abandoned_before: datetime
    ) -> list[Document]:
        """Deleted documents, and uploads that were started but never completed."""
        result = await self.session.exec(
            select(Document).where(
                or_(
                    col(Document.deleted_at) < deleted_before,
                    (col(Document.status) == DocumentStatus.PENDING_UPLOAD)
                    & (col(Document.created_at) < abandoned_before),
                )
            )
        )
        return list(result.all())

    async def existing_ids_including_deleted(self, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        wanted = list(ids)
        if not wanted:
            return set()
        result = await self.session.exec(select(Document.id).where(col(Document.id).in_(wanted)))
        return set(result.all())

    async def any_in_workspace_including_deleted(self, workspace_id: uuid.UUID) -> bool:
        result = await self.session.exec(
            select(Document.id).where(Document.workspace_id == workspace_id).limit(1)
        )
        return result.first() is not None

    async def any_ready(self, workspace_id: uuid.UUID) -> bool:
        """Whether the workspace has a document retrieval can search (uses the status index)."""
        result = await self.session.exec(
            select(Document.id)
            .where(
                Document.workspace_id == workspace_id,
                Document.status == DocumentStatus.READY,
                col(Document.deleted_at).is_(None),
            )
            .limit(1)
        )
        return result.first() is not None

    async def stale_workspace_ids(self, model: str, dimensions: int) -> list[uuid.UUID]:
        """Workspaces with a ready document embedded with another model or size."""
        result = await self.session.exec(
            select(Document.workspace_id)
            .where(
                Document.status == DocumentStatus.READY,
                col(Document.deleted_at).is_(None),
                _embedded_differently(model, dimensions),
            )
            .distinct()
        )
        return list(result.all())

    async def requeue_in_workspace(
        self, workspace_id: uuid.UUID, *, stale_for: tuple[str, int] | None
    ) -> list[tuple[uuid.UUID, bool]]:
        """Queue a workspace's documents to be embedded again: [(id, was ready)].

        With `stale_for=(model, dimensions)`, only the ready documents embedded with another
        model or size. Without it, every ready and failed document. Documents that are
        already queued or processing are left alone.
        """
        query = select(Document.id, Document.status).where(
            Document.workspace_id == workspace_id, col(Document.deleted_at).is_(None)
        )
        if stale_for is None:
            query = query.where(col(Document.status).in_(REQUEUEABLE))
        else:
            query = query.where(
                Document.status == DocumentStatus.READY, _embedded_differently(*stale_for)
            )
        rows = (await self.session.exec(query.with_for_update())).all()
        if rows:
            await self.session.exec(
                update(Document)
                .where(col(Document.id).in_([row[0] for row in rows]))
                .values(status=DocumentStatus.QUEUED, error=None)
            )
        return [(document_id, status == DocumentStatus.READY) for document_id, status in rows]

    def add(self, document: Document) -> Document:
        self.session.add(document)
        return document

    async def delete(self, document: Document) -> None:
        """Hard delete. Its chunks go with it (ON DELETE CASCADE)."""
        await self.session.delete(document)


# Candidates the HNSW scan looks at. It must be at least the LIMIT, or fewer rows come back.
HNSW_EF_SEARCH = 100
RRF_K = 60  # reciprocal rank fusion: score = sum of 1 / (RRF_K + rank) over both lists


@dataclass(frozen=True)
class ChunkMatch:
    chunk: DocumentChunk
    filename: str
    # Vector search: cosine similarity (1 = same direction). Hybrid: the fused RRF score.
    score: float


def _searchable(workspace_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    """Chunks retrieval may return: this workspace only, of ready, undeleted documents."""
    return (
        col(DocumentChunk.workspace_id) == workspace_id,
        col(Document.status) == DocumentStatus.READY,
        col(Document.deleted_at).is_(None),
    )


def _cosine_distance(embedding: list[float]) -> ColumnElement[float]:
    """`embedding <=> query`, with the query cast to the column's type (vector or halfvec),
    so the operator is the one the HNSW index was built for and the planner can use it."""
    query = bindparam("query_embedding", embedding, type_=EMBEDDING_TYPE)
    return col(DocumentChunk.embedding).op("<=>", return_type=Float)(cast(query, EMBEDDING_TYPE))


def _any_word_query(query_text: str) -> ColumnElement[Any]:
    """websearch_to_tsquery('english', ...) with its terms OR-ed instead of AND-ed.

    It still parses, stems and drops stop words (and keeps "quoted phrases" and -exclusions),
    but a question must not need every one of its words in one chunk to match: ts_rank_cd
    ranks the chunks that cover more of them higher.
    """
    parsed = func.websearch_to_tsquery(
        literal_column("'english'::regconfig"), bindparam("query_text", query_text)
    )
    return cast(func.replace(cast(parsed, Text), " & ", " | "), TSQUERY)


def _nearest_conditions(
    workspace_id: uuid.UUID, distance: ColumnElement[float], min_similarity: float
) -> list[ColumnElement[bool]]:
    conditions = list(_searchable(workspace_id))
    if min_similarity > 0:
        conditions.append(distance <= 1 - min_similarity)
    return conditions


class ChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def replace_for_document(
        self, document_id: uuid.UUID, chunks: list[DocumentChunk]
    ) -> None:
        """Swap a document's chunks. Run it in the transaction that marks the document ready."""
        await self.session.exec(
            delete(DocumentChunk).where(col(DocumentChunk.document_id) == document_id)
        )
        self.session.add_all(chunks)

    async def list_page(
        self, document_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[DocumentChunk], int]:
        condition = col(DocumentChunk.document_id) == document_id
        total = (
            await self.session.exec(
                select(func.count()).select_from(DocumentChunk).where(condition)
            )
        ).one()
        rows = await self.session.exec(
            select(DocumentChunk)
            .where(condition)
            .order_by(col(DocumentChunk.ordinal))
            .limit(limit)
            .offset(offset)
        )
        return list(rows.all()), total

    # Retrieval. Every query filters on workspace_id here, never in the caller. ------------

    async def search_vector(
        self,
        workspace_id: uuid.UUID,
        embedding: list[float],
        *,
        limit: int,
        min_similarity: float = 0.0,
    ) -> list[ChunkMatch]:
        """The `limit` chunks nearest to `embedding`, most similar first."""
        await self._tune_hnsw(limit)
        distance = _cosine_distance(embedding)
        query = (
            select(DocumentChunk, Document.filename, distance.label("distance"))
            .join(Document, col(Document.id) == col(DocumentChunk.document_id))
            .where(*_nearest_conditions(workspace_id, distance, min_similarity))
            .order_by(distance)
            .limit(limit)
        )
        rows = (await self.session.exec(query)).all()
        matches = [ChunkMatch(chunk, filename, 1 - d) for chunk, filename, d in rows]
        # An iterative scan in relaxed order can return neighbours slightly out of order.
        return sorted(matches, key=lambda m: m.score, reverse=True)

    async def search_hybrid(
        self,
        workspace_id: uuid.UUID,
        embedding: list[float],
        query_text: str,
        *,
        limit: int,
        candidates: int,
        min_similarity: float = 0.0,
    ) -> list[ChunkMatch]:
        """Vector and full-text candidates fused with reciprocal rank fusion, best first.

        Each list contributes its top `candidates`. `min_similarity` filters the vector list
        only: a keyword match is evidence on its own, even when the embedding disagrees.
        """
        await self._tune_hnsw(candidates)
        distance = _cosine_distance(embedding)
        nearest = (
            select(col(DocumentChunk.id).label("id"), distance.label("distance"))
            .join(Document, col(Document.id) == col(DocumentChunk.document_id))
            .where(*_nearest_conditions(workspace_id, distance, min_similarity))
            .order_by(distance)
            .limit(candidates)
            .subquery("nearest")
        )
        vec = select(
            nearest.c.id, func.row_number().over(order_by=nearest.c.distance).label("r")
        ).cte("vec")

        tsquery = _any_word_query(query_text)
        rank = func.ts_rank_cd(document_chunks_tsv, tsquery)
        matched = (
            select(col(DocumentChunk.id).label("id"), rank.label("rank"))
            .join(Document, col(Document.id) == col(DocumentChunk.document_id))
            .where(*_searchable(workspace_id), document_chunks_tsv.op("@@")(tsquery))
            .order_by(rank.desc())
            .limit(candidates)
            .subquery("matched")
        )
        kw = select(
            matched.c.id, func.row_number().over(order_by=matched.c.rank.desc()).label("r")
        ).cte("kw")

        fused_score: ColumnElement[Any] = func.coalesce(1.0 / (RRF_K + vec.c.r), 0.0) + (
            func.coalesce(1.0 / (RRF_K + kw.c.r), 0.0)
        )
        fused = (
            select(func.coalesce(vec.c.id, kw.c.id).label("id"), fused_score.label("score"))
            .select_from(vec.join(kw, vec.c.id == kw.c.id, full=True))
            .subquery("fused")
        )
        query = (
            select(DocumentChunk, Document.filename, fused.c.score)
            .join(fused, fused.c.id == col(DocumentChunk.id))
            .join(Document, col(Document.id) == col(DocumentChunk.document_id))
            .order_by(fused.c.score.desc(), col(DocumentChunk.id))
            .limit(limit)
        )
        rows = (await self.session.exec(query)).all()
        return [ChunkMatch(chunk, filename, float(score)) for chunk, filename, score in rows]

    async def _tune_hnsw(self, limit: int) -> None:
        """Settings for this transaction's HNSW scans.

        `iterative_scan` (pgvector 0.8+) keeps scanning when the workspace filter removes
        most of the nearest neighbours, so a small workspace in a big table still gets
        `limit` rows. Older pgvector ignores it (with a warning in the server log).
        """
        ef_search = max(HNSW_EF_SEARCH, limit)
        await self.session.exec(text(f"SET LOCAL hnsw.ef_search = {ef_search}"))  # type: ignore[call-overload]
        await self.session.exec(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))  # type: ignore[call-overload]


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, conversation_id: uuid.UUID) -> Conversation | None:
        return await self.session.get(Conversation, conversation_id)

    async def get_for_user(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID
    ) -> Conversation | None:
        """The conversation, only if `user_id` owns it."""
        result = await self.session.exec(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.user_id == user_id
            )
        )
        return result.first()

    async def list_page(
        self,
        user_id: uuid.UUID,
        *,
        archived: bool,
        query: str | None,
        workspace_id: uuid.UUID | None = None,
        limit: int,
        offset: int,
    ) -> tuple[list[Conversation], int]:
        """A user's conversations: pinned first, then the most recently active."""
        archived_at = col(Conversation.archived_at)
        conditions: list[ColumnElement[bool]] = [
            col(Conversation.user_id) == user_id,
            archived_at.is_not(None) if archived else archived_at.is_(None),
        ]
        if query:
            conditions.append(col(Conversation.title).icontains(query, autoescape=True))
        if workspace_id:
            conditions.append(col(Conversation.workspace_id) == workspace_id)
        total = (
            await self.session.exec(
                select(func.count()).select_from(Conversation).where(*conditions)
            )
        ).one()
        rows = await self.session.exec(
            select(Conversation)
            .where(*conditions)
            .order_by(col(Conversation.pinned).desc(), col(Conversation.last_message_at).desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows.all()), total

    def add(self, conversation: Conversation) -> Conversation:
        self.session.add(conversation)
        return conversation

    async def delete(self, conversation: Conversation) -> None:
        await self.session.delete(conversation)

    async def detach_workspace(self, workspace_id: uuid.UUID) -> None:
        """Turn a deleted workspace's conversations into plain chats."""
        await self.session.exec(
            update(Conversation)
            .where(col(Conversation.workspace_id) == workspace_id)
            .values(workspace_id=None)
        )


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, message_id: uuid.UUID) -> Message | None:
        return await self.session.get(Message, message_id)

    async def get_in_conversation(
        self, conversation_id: uuid.UUID, message_id: uuid.UUID
    ) -> Message | None:
        result = await self.session.exec(
            select(Message).where(
                Message.id == message_id, Message.conversation_id == conversation_id
            )
        )
        return result.first()

    async def list_for_conversation(self, conversation_id: uuid.UUID) -> list[Message]:
        """Every message, oldest first."""
        result = await self.session.exec(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(col(Message.created_at))
        )
        return list(result.all())

    async def latest(self, conversation_id: uuid.UUID) -> Message | None:
        """The newest message: the leaf of the branch a new message continues by default."""
        result = await self.session.exec(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(col(Message.created_at).desc())
            .limit(1)
        )
        return result.first()

    async def branch(
        self,
        conversation_id: uuid.UUID,
        leaf_id: uuid.UUID,
        *,
        limit: int,
        stop_at: uuid.UUID | None = None,
    ) -> list[Message]:
        """`leaf_id` and its ancestors, newest first: at most `limit` of them.

        The walk ends at the root, or at `stop_at` (which is included) when it is on the way.
        """
        start = (
            sa.select(
                col(Message.id).label("id"),
                col(Message.parent_id).label("parent_id"),
                sa.literal(0).label("depth"),
            )
            .where(col(Message.id) == leaf_id, col(Message.conversation_id) == conversation_id)
            .cte("branch", recursive=True)
        )
        step = sa.select(
            col(Message.id), col(Message.parent_id), (start.c.depth + 1).label("depth")
        ).where(col(Message.id) == start.c.parent_id, start.c.depth < limit - 1)
        if stop_at is not None:
            step = step.where(start.c.id != stop_at)
        walk = start.union_all(step)
        result = await self.session.exec(
            select(Message).join(walk, col(Message.id) == walk.c.id).order_by(walk.c.depth)
        )
        return list(result.all())

    async def first_messages(self, conversation_id: uuid.UUID, limit: int) -> list[Message]:
        """The opening complete messages, oldest first (what a title is written from)."""
        result = await self.session.exec(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.status == MessageStatus.COMPLETE,
            )
            .order_by(col(Message.created_at))
            .limit(limit)
        )
        return list(result.all())

    def add(self, message: Message) -> Message:
        self.session.add(message)
        return message

    async def fail_streaming_before(self, cutoff: datetime, error: str) -> int:
        """Mark replies still `streaming` that started before `cutoff` as failed."""
        result = await self.session.exec(
            update(Message)
            .where(col(Message.status) == MessageStatus.STREAMING, col(Message.created_at) < cutoff)
            .values(status=MessageStatus.ERROR, error=error)
        )
        return result.rowcount


class FeedbackRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, message_id: uuid.UUID, user_id: uuid.UUID) -> MessageFeedback | None:
        return await self.session.get(MessageFeedback, (message_id, user_id))

    async def for_messages(
        self, message_ids: list[uuid.UUID], user_id: uuid.UUID
    ) -> dict[uuid.UUID, MessageFeedback]:
        """`user_id`'s feedback on any of `message_ids`, by message id."""
        if not message_ids:
            return {}
        result = await self.session.exec(
            select(MessageFeedback).where(
                col(MessageFeedback.message_id).in_(message_ids),
                MessageFeedback.user_id == user_id,
            )
        )
        return {f.message_id: f for f in result.all()}

    def add(self, feedback: MessageFeedback) -> MessageFeedback:
        self.session.add(feedback)
        return feedback

    async def delete(self, feedback: MessageFeedback) -> None:
        await self.session.delete(feedback)
