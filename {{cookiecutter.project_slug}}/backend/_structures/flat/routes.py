"""HTTP routes. No business rules here."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile, status
from fastapi.security import OAuth2PasswordRequestForm

from app.core.config import settings
from app.core.db import SessionDep
from app.core.pagination import PaginationDep
from app.core.rate_limit import RateLimit
from app.core.schemas import Message, Page
from app.core.sse import EventStreamResponse
from app.deps import CurrentUser, SuperUser, UserRateLimit
from app.models import DocumentStatus
from app.schemas import (
    ChunkRead,
    ConversationCreate,
    ConversationDetail,
    ConversationRead,
    ConversationUpdate,
    DocumentDetail,
    DocumentRead,
    DocumentUpload,
    DocumentUploadInit,
    EmailRequest,
    ExportFormat,
    FeedbackCreate,
    FeedbackRead,
    InviteAccept,
    InviteCandidate,
    InviteCreate,
    InviteRead,
    LLMHealth,
    MemberRead,
    MemberUpdate,
    MessageCreate,
    ModelList,
    PasswordChange,
    PasswordResetConfirm,
    RefreshRequest,
    RegenerateRequest,
    SearchHit,
    SearchRequest,
    TokenPair,
    TokenRequest,
    UserAdminUpdate,
    UserCreate,
    UserRead,
    UserUpdateMe,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.services import (
    AuthService,
    ChatService,
    ConversationService,
    DocumentService,
    LLMService,
    RetrievalService,
    UserService,
    WorkspaceService,
)

auth_router = APIRouter(prefix="/auth", tags=["auth"])


def get_auth_service(session: SessionDep) -> AuthService:
    return AuthService(session)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


@auth_router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RateLimit("register", limit=10, window=3600))],
)
async def register(data: UserCreate, service: AuthServiceDep) -> UserRead:
    return UserRead.model_validate(await service.register(data))


@auth_router.post(
    "/login",
    response_model=TokenPair,
    dependencies=[Depends(RateLimit("login", limit=10, window=60))],
)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], service: AuthServiceDep
) -> TokenPair:
    """OAuth2 password flow. `username` may be the username or the email address."""
    return await service.login(form.username, form.password)


@auth_router.post(
    "/refresh",
    response_model=TokenPair,
    dependencies=[Depends(RateLimit("refresh", limit=30, window=60))],
)
async def refresh(data: RefreshRequest, service: AuthServiceDep) -> TokenPair:
    return await service.refresh(data.refresh_token)


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(data: RefreshRequest, service: AuthServiceDep) -> None:
    await service.logout(data.refresh_token)


@auth_router.post("/verify-email", response_model=UserRead)
async def verify_email(data: TokenRequest, service: AuthServiceDep) -> UserRead:
    return UserRead.model_validate(await service.verify_email(data.token))


@auth_router.post(
    "/resend-verification",
    response_model=Message,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(RateLimit("resend-verification", limit=3, window=600))],
)
async def resend_verification(data: EmailRequest, service: AuthServiceDep) -> Message:
    await service.resend_verification(data.email)
    return Message(detail="If that account needs verification, an email is on its way.")


@auth_router.post(
    "/forgot-password",
    response_model=Message,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(RateLimit("forgot-password", limit=3, window=600))],
)
async def forgot_password(data: EmailRequest, service: AuthServiceDep) -> Message:
    await service.forgot_password(data.email)
    return Message(detail="If that account exists, a reset link is on its way.")


@auth_router.post(
    "/reset-password",
    response_model=Message,
    dependencies=[Depends(RateLimit("reset-password", limit=10, window=600))],
)
async def reset_password(data: PasswordResetConfirm, service: AuthServiceDep) -> Message:
    await service.reset_password(data.token, data.new_password)
    return Message(detail="Password updated. Please log in again.")


users_router = APIRouter(prefix="/users", tags=["users"])


def get_user_service(session: SessionDep) -> UserService:
    return UserService(session)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]


@users_router.get("/me", response_model=UserRead)
async def read_me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


@users_router.patch("/me", response_model=UserRead)
async def update_me(data: UserUpdateMe, user: CurrentUser, service: UserServiceDep) -> UserRead:
    return UserRead.model_validate(await service.update_me(user, data))


@users_router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(data: PasswordChange, user: CurrentUser, service: UserServiceDep) -> None:
    await service.change_password(user, data)


@users_router.get("", response_model=Page[UserRead])
async def list_users(_: SuperUser, page: PaginationDep, service: UserServiceDep) -> Page[UserRead]:
    return await service.list_users(page.limit, page.offset)


@users_router.get("/{user_id}", response_model=UserRead)
async def get_user(user_id: uuid.UUID, _: SuperUser, service: UserServiceDep) -> UserRead:
    return UserRead.model_validate(await service.get_user(user_id))


@users_router.patch("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: uuid.UUID, data: UserAdminUpdate, _: SuperUser, service: UserServiceDep
) -> UserRead:
    return UserRead.model_validate(await service.admin_update(user_id, data))


llm_router = APIRouter(tags=["llm"])


def get_llm_service() -> LLMService:
    return LLMService()


LLMServiceDep = Annotated[LLMService, Depends(get_llm_service)]


@llm_router.get("/models", response_model=ModelList)
async def list_models(_: CurrentUser, service: LLMServiceDep) -> ModelList:
    """Models the chat model picker may offer."""
    return await service.list_models()


@llm_router.get(
    "/health/llm",
    response_model=LLMHealth,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": LLMHealth}},
)
async def llm_health(_: SuperUser, response: Response, service: LLMServiceDep) -> LLMHealth:
    """One tiny completion and one embedding against the real endpoint. Useful after deploys."""
    health = await service.health()
    if health.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return health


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


documents_router = APIRouter(tags=["documents"])
upload_limit = UserRateLimit("document-uploads", limit=120, window=3600)


def get_document_service(session: SessionDep) -> DocumentService:
    return DocumentService(session)


def get_retrieval_service(session: SessionDep) -> RetrievalService:
    return RetrievalService(session)


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]
RetrievalServiceDep = Annotated[RetrievalService, Depends(get_retrieval_service)]


@documents_router.get("/workspaces/{workspace_id}/documents", response_model=list[DocumentRead])
async def list_documents(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    service: DocumentServiceDep,
    status: DocumentStatus | None = None,
) -> list[DocumentRead]:
    """The knowledge base, newest first. Poll it: `progress` shows where processing is."""
    return await service.list_documents(user, workspace_id, status)


@documents_router.post(
    "/workspaces/{workspace_id}/documents",
    response_model=DocumentUpload,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(upload_limit)],
)
async def init_upload(
    workspace_id: uuid.UUID,
    data: DocumentUploadInit,
    user: CurrentUser,
    service: DocumentServiceDep,
) -> DocumentUpload:
    """Start a direct upload. POST the file to `upload.url` with `upload.fields`, then call
    `/documents/{id}/complete`. The same file twice in a workspace is a 409."""
    return await service.init_upload(user, workspace_id, data)


@documents_router.post(
    "/workspaces/{workspace_id}/documents/upload",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(upload_limit)],
)
async def upload_document(
    workspace_id: uuid.UUID, file: UploadFile, user: CurrentUser, service: DocumentServiceDep
) -> DocumentRead:
    """Upload through the API in one multipart request (for API clients and scripts).

    Browsers should prefer the direct upload: this one passes the whole file through the API.
    """
    return await service.upload_file(
        user,
        workspace_id,
        filename=file.filename or "document",
        content_type=file.content_type,
        file=file.file,
    )


@documents_router.post("/documents/{document_id}/complete", response_model=DocumentRead)
async def complete_upload(
    document_id: uuid.UUID, user: CurrentUser, service: DocumentServiceDep
) -> DocumentRead:
    """The direct upload finished: check the file is in storage and queue its processing."""
    return await service.complete(user, document_id)


@documents_router.get("/documents/{document_id}", response_model=DocumentDetail)
async def get_document(
    document_id: uuid.UUID, user: CurrentUser, service: DocumentServiceDep
) -> DocumentDetail:
    """The document and a short-lived download link."""
    return await service.detail(user, document_id)


@documents_router.get("/documents/{document_id}/chunks", response_model=Page[ChunkRead])
async def list_chunks(
    document_id: uuid.UUID, user: CurrentUser, page: PaginationDep, service: DocumentServiceDep
) -> Page[ChunkRead]:
    """How the document was split, in order (for debugging retrieval)."""
    return await service.list_chunks(user, document_id, limit=page.limit, offset=page.offset)


@documents_router.post("/documents/{document_id}/reindex", response_model=DocumentRead)
async def reindex_document(
    document_id: uuid.UUID,
    user: CurrentUser,
    service: DocumentServiceDep,
    reparse: Annotated[bool, Query(description="Parse the original file again")] = False,
) -> DocumentRead:
    """Chunk and embed again (e.g. after changing CHUNK_TOKENS, or after a failure)."""
    return await service.reindex(user, document_id, reparse=reparse)


@documents_router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID, user: CurrentUser, service: DocumentServiceDep
) -> None:
    await service.delete(user, document_id)


@documents_router.post(
    "/workspaces/{workspace_id}/search",
    response_model=list[SearchHit],
    dependencies=[Depends(UserRateLimit("workspace-search", limit=60, window=60))],
)
async def search_workspace(
    workspace_id: uuid.UUID, data: SearchRequest, user: CurrentUser, service: RetrievalServiceDep
) -> list[SearchHit]:
    """Retrieval only, best first: what a chat question would be given (for debugging).

    Uses RAG_HYBRID_SEARCH and RAG_MIN_SCORE like the chat; `k` defaults to RAG_TOP_K.
    A 503 means the embedding model could not be reached.
    """
    return await service.search(user, workspace_id, data)


conversations_router = APIRouter(prefix="/conversations", tags=["conversations"])
messages_router = APIRouter(prefix="/messages", tags=["conversations"])


def get_conversation_service(session: SessionDep) -> ConversationService:
    return ConversationService(session)


def get_chat_service(session: SessionDep) -> ChatService:
    return ChatService(session)


ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]
ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
MessagesRateLimit = Depends(
    UserRateLimit("chat-messages", limit=settings.CHAT_MESSAGES_PER_MINUTE, window=60)
)
STREAM_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {"content": {"text/event-stream": {}}}
}


@conversations_router.get("", response_model=Page[ConversationRead])
async def list_conversations(
    user: CurrentUser,
    page: PaginationDep,
    service: ConversationServiceDep,
    archived: bool = False,
    q: Annotated[
        str | None, Query(max_length=200, description="Search in titles (case-insensitive)")
    ] = None,
    workspace_id: uuid.UUID | None = None,
) -> Page[ConversationRead]:
    """Your conversations: pinned first, then the most recently active."""
    return await service.list_page(
        user,
        archived=archived,
        query=q,
        workspace_id=workspace_id,
        limit=page.limit,
        offset=page.offset,
    )


@conversations_router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    data: ConversationCreate, user: CurrentUser, service: ConversationServiceDep
) -> ConversationRead:
    return ConversationRead.model_validate(await service.create(user, data))


@conversations_router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID, user: CurrentUser, service: ConversationServiceDep
) -> ConversationDetail:
    """The conversation and the messages of every branch, oldest first (see `parent_id`)."""
    return await service.detail(user, conversation_id)


@conversations_router.get(
    "/{conversation_id}/export",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {"text/markdown": {}, "application/json": {}}},
    },
)
async def download_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    service: ConversationServiceDep,
    format: ExportFormat = ExportFormat.MARKDOWN,
    leaf_id: Annotated[
        uuid.UUID | None, Query(description="The branch ending here; default: the newest")
    ] = None,
) -> Response:
    """Download one branch of the conversation as Markdown or JSON."""
    file = await service.export(user, conversation_id, format, leaf_id)
    return Response(
        file.content,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{file.filename}"'},
    )


@conversations_router.patch("/{conversation_id}", response_model=ConversationRead)
async def update_conversation(
    conversation_id: uuid.UUID,
    data: ConversationUpdate,
    user: CurrentUser,
    service: ConversationServiceDep,
) -> ConversationRead:
    return ConversationRead.model_validate(await service.update(user, conversation_id, data))


@conversations_router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID, user: CurrentUser, service: ConversationServiceDep
) -> None:
    await service.delete(user, conversation_id)


@conversations_router.post(
    "/{conversation_id}/messages",
    response_class=EventStreamResponse,
    responses=STREAM_RESPONSES,
    dependencies=[MessagesRateLimit],
)
async def send_message(
    conversation_id: uuid.UUID,
    data: MessageCreate,
    user: CurrentUser,
    request: Request,
    service: ChatServiceDep,
) -> EventStreamResponse:
    """Send a message and stream the reply as server-sent events.

    Events, in order: `message.created` {user_message_id, assistant_message_id, parent_id
    (the question's)}; in a workspace with ready documents and `use_kb`, `retrieval` {status:
    ok|unavailable, citations: [{n, chunk_id, document_id, filename, page, score}], query,
    message?}; any number of `delta` {text}, then `usage` {prompt_tokens, completion_tokens,
    cost_usd} and `done` {status: complete|cancelled}, or a single `error` {message, code}.

    `unavailable` means the knowledge base could not be searched (usually the embedding model
    is down): the reply is still written, without context, and keeps `retrieval_error`.

    `parent_id` picks the reply this message follows (to edit an earlier question, send its
    parent: the edit becomes a sibling branch). Leave it out to continue the newest message.
    """
    stream = await service.send(user, conversation_id, data)
    return EventStreamResponse(stream.events(request.is_disconnected))


@conversations_router.post(
    "/{conversation_id}/messages/{message_id}/regenerate",
    response_class=EventStreamResponse,
    responses=STREAM_RESPONSES,
    dependencies=[MessagesRateLimit],
)
async def regenerate_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user: CurrentUser,
    request: Request,
    service: ChatServiceDep,
    data: RegenerateRequest | None = None,
) -> EventStreamResponse:
    """Write a new reply to the question of reply `message_id` (or to question `message_id`).

    The new reply is a sibling of the old one, which is kept. Same events as sending.
    """
    stream = await service.regenerate(
        user, conversation_id, message_id, data or RegenerateRequest()
    )
    return EventStreamResponse(stream.events(request.is_disconnected))


@conversations_router.post(
    "/{conversation_id}/messages/{message_id}/stop",
    response_model=Message,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(UserRateLimit("chat-stop", limit=60, window=60))],
)
async def stop_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user: CurrentUser,
    service: ChatServiceDep,
) -> Message:
    """Ask a streaming reply to stop. It ends with `done` {status: cancelled}, text kept."""
    await service.request_stop(user, conversation_id, message_id)
    return Message(detail="Stop requested")


@messages_router.post("/{message_id}/feedback", response_model=FeedbackRead)
async def rate_message(
    message_id: uuid.UUID,
    data: FeedbackCreate,
    user: CurrentUser,
    service: ConversationServiceDep,
) -> FeedbackRead:
    """Rate a reply in one of your conversations: +1 or -1, with an optional comment."""
    return await service.rate(user, message_id, data)


@messages_router.delete("/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def unrate_message(
    message_id: uuid.UUID, user: CurrentUser, service: ConversationServiceDep
) -> None:
    await service.unrate(user, message_id)
