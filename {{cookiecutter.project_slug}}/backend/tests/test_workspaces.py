"""Workspaces: personal workspaces, roles (404 for strangers, 403 for low roles), invites."""

import hashlib
import re
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.core.celery_app import celery_app
from app.core.db import engine
from app.core.email import outbox
from tests.conftest import API, bearer, login, register

pytestmark = pytest.mark.anyio


async def signed_in(client: AsyncClient, username: str) -> dict[str, str]:
    await register(client, username)
    return bearer(await login(client, username))


async def new_workspace(client: AsyncClient, headers: dict, name: str = "Team") -> dict:
    response = await client.post(f"{API}/workspaces", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def invite_token() -> str:
    match = re.search(r"/invite\?token=([\w-]+)", outbox[-1].get_content())
    assert match, "no invite link in the last email"
    return match.group(1)


async def add_member(
    client: AsyncClient, owner: dict, workspace: dict, username: str, role: str
) -> dict[str, str]:
    """Invite `username` (registering them) and accept: their auth headers."""
    headers = await signed_in(client, username)
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": f"{username}@example.com", "role": role},
        headers=owner,
    )
    assert response.status_code == 201, response.text
    response = await client.post(
        f"{API}/invites/accept", json={"token": invite_token()}, headers=headers
    )
    assert response.status_code == 200, response.text
    return headers


async def member_id(client: AsyncClient, headers: dict, workspace: dict, username: str) -> str:
    response = await client.get(f"{API}/workspaces/{workspace['id']}/members", headers=headers)
    return next(m["user_id"] for m in response.json() if m["username"] == username)


# Personal workspaces ---------------------------------------------------------------------


async def test_registration_creates_a_personal_workspace(
    client: AsyncClient, user_headers: dict
) -> None:
    response = await client.get(f"{API}/workspaces", headers=user_headers)
    assert response.status_code == 200
    [personal] = response.json()
    assert personal["is_personal"] is True
    assert personal["role"] == "owner"
    assert personal["name"] == "Personal"

    response = await client.delete(f"{API}/workspaces/{personal['id']}", headers=user_headers)
    assert response.status_code == 400


async def test_superusers_from_the_cli_get_one_too(
    client: AsyncClient, admin_headers: dict
) -> None:
    response = await client.get(f"{API}/workspaces", headers=admin_headers)
    assert [w["is_personal"] for w in response.json()] == [True]


# Workspaces and roles --------------------------------------------------------------------


async def test_create_update_list_and_delete(client: AsyncClient, user_headers: dict) -> None:
    workspace = await new_workspace(client, user_headers, "Research Team")
    assert workspace["role"] == "owner"
    assert workspace["slug"].startswith("research-team-")

    response = await client.patch(
        f"{API}/workspaces/{workspace['id']}",
        json={"system_prompt": "Answer in French.", "default_model": "test-chat", "name": None},
        headers=user_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["system_prompt"] == "Answer in French."
    assert response.json()["name"] == "Research Team"

    names = [
        w["name"] for w in (await client.get(f"{API}/workspaces", headers=user_headers)).json()
    ]
    assert names == ["Personal", "Research Team"]

    response = await client.delete(f"{API}/workspaces/{workspace['id']}", headers=user_headers)
    assert response.status_code == 204
    response = await client.get(f"{API}/workspaces/{workspace['id']}", headers=user_headers)
    assert response.status_code == 404


async def test_strangers_get_404_and_low_roles_get_403(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers)
    stranger = await signed_in(client, "mallory")
    for method, path in (
        ("GET", ""),
        ("PATCH", ""),
        ("DELETE", ""),
        ("GET", "/members"),
        ("GET", "/documents"),
    ):
        response = await client.request(
            method, f"{API}/workspaces/{workspace['id']}{path}", json={}, headers=stranger
        )
        assert response.status_code == 404, (method, path)

    viewer = await add_member(client, user_headers, workspace, "victor", "viewer")
    assert (await client.get(f"{API}/workspaces/{workspace['id']}", headers=viewer)).json()[
        "role"
    ] == "viewer"
    assert (
        await client.get(f"{API}/workspaces/{workspace['id']}/members", headers=viewer)
    ).status_code == 200
    response = await client.patch(
        f"{API}/workspaces/{workspace['id']}", json={"name": "Mine"}, headers=viewer
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "This needs the admin role in this workspace"
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": "x@example.com"},
        headers=viewer,
    )
    assert response.status_code == 403


async def test_only_the_owner_manages_admins(client: AsyncClient, user_headers: dict) -> None:
    workspace = await new_workspace(client, user_headers)
    admin = await add_member(client, user_headers, workspace, "adam", "admin")
    await add_member(client, user_headers, workspace, "eddie", "editor")
    eddie = await member_id(client, admin, workspace, "eddie")
    adam = await member_id(client, admin, workspace, "adam")
    owner = await member_id(client, admin, workspace, "alice")
    base = f"{API}/workspaces/{workspace['id']}/members"

    response = await client.patch(f"{base}/{eddie}", json={"role": "viewer"}, headers=admin)
    assert response.status_code == 200
    assert response.json()["role"] == "viewer"
    assert (
        await client.patch(f"{base}/{eddie}", json={"role": "admin"}, headers=admin)
    ).status_code == 403
    assert (await client.delete(f"{base}/{owner}", headers=admin)).status_code == 403
    assert (
        await client.patch(f"{base}/{owner}", json={"role": "viewer"}, headers=user_headers)
    ).status_code == 403
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": "boss@example.com", "role": "admin"},
        headers=admin,
    )
    assert response.status_code == 403

    # The owner can; and members may leave.
    assert (await client.delete(f"{base}/{adam}", headers=user_headers)).status_code == 204
    assert (
        await client.get(f"{API}/workspaces/{workspace['id']}", headers=admin)
    ).status_code == 404
    assert (await client.delete(f"{base}/{owner}", headers=user_headers)).status_code == 400


async def test_members_may_leave(client: AsyncClient, user_headers: dict) -> None:
    workspace = await new_workspace(client, user_headers)
    viewer = await add_member(client, user_headers, workspace, "victor", "viewer")
    victor = await member_id(client, viewer, workspace, "victor")
    response = await client.delete(
        f"{API}/workspaces/{workspace['id']}/members/{victor}", headers=viewer
    )
    assert response.status_code == 204
    names = [w["name"] for w in (await client.get(f"{API}/workspaces", headers=viewer)).json()]
    assert names == ["Personal"]


# Invites ---------------------------------------------------------------------------------


async def test_invites_store_only_a_hash_and_work_once(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers, "Docs")
    bob = await signed_in(client, "bob")
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": "BOB@example.com", "role": "editor"},
        headers=user_headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["email"] == "bob@example.com"
    assert outbox[-1]["To"] == "bob@example.com"
    assert "Docs" in outbox[-1]["Subject"]
    token = invite_token()

    async with engine.connect() as connection:
        stored = (await connection.execute(text("SELECT token_hash FROM workspace_invites"))).all()
    assert stored == [(hashlib.sha256(token.encode()).hexdigest(),)]

    listed = await client.get(f"{API}/workspaces/{workspace['id']}/invites", headers=user_headers)
    assert [i["email"] for i in listed.json()] == ["bob@example.com"]

    response = await client.post(f"{API}/invites/accept", json={"token": token}, headers=bob)
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "editor"
    assert response.json()["name"] == "Docs"
    again = await client.post(f"{API}/invites/accept", json={"token": token}, headers=bob)
    assert again.status_code == 400
    listed = await client.get(f"{API}/workspaces/{workspace['id']}/invites", headers=user_headers)
    assert listed.json() == []

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": "bob@example.com"},
        headers=user_headers,
    )
    assert response.status_code == 409


async def test_invites_only_work_for_their_address_and_until_they_expire(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers)
    await client.post(
        f"{API}/workspaces/{workspace['id']}/invites",
        json={"email": "carol@example.com"},
        headers=user_headers,
    )
    token = invite_token()
    mallory = await signed_in(client, "mallory")
    response = await client.post(f"{API}/invites/accept", json={"token": token}, headers=mallory)
    assert response.status_code == 403

    carol = await signed_in(client, "carol")
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE workspace_invites SET expires_at = :t"),
            {"t": datetime.now(UTC) - timedelta(minutes=1)},
        )
    response = await client.post(f"{API}/invites/accept", json={"token": token}, headers=carol)
    assert response.status_code == 400
    response = await client.post(
        f"{API}/invites/accept", json={"token": "not-a-token"}, headers=carol
    )
    assert response.status_code == 400


async def test_a_new_invite_replaces_the_old_one_and_can_be_revoked(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers)
    url = f"{API}/workspaces/{workspace['id']}/invites"
    await client.post(url, json={"email": "dan@example.com"}, headers=user_headers)
    first = invite_token()
    second = (
        await client.post(url, json={"email": "dan@example.com"}, headers=user_headers)
    ).json()
    dan = await signed_in(client, "dan")
    response = await client.post(f"{API}/invites/accept", json={"token": first}, headers=dan)
    assert response.status_code == 400

    assert (await client.delete(f"{url}/{second['id']}", headers=user_headers)).status_code == 204
    assert (await client.get(url, headers=user_headers)).json() == []


async def test_invite_search_finds_users_by_username_email_or_name(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers)
    url = f"{API}/workspaces/{workspace['id']}/invite-candidates"
    await add_member(client, user_headers, workspace, "dee", "viewer")
    for username in ("adeel", "deena", "frank"):
        await signed_in(client, username)

    async def search(q: str) -> list[dict]:
        response = await client.get(url, params={"q": q}, headers=user_headers)
        assert response.status_code == 200, response.text
        return response.json()

    # The exact match first, then prefixes, then the rest; members are flagged.
    found = await search("DEE")
    assert [(u["username"], u["is_member"]) for u in found] == [
        ("dee", True),
        ("deena", False),
        ("adeel", False),
    ]
    assert found[1]["email"] == "deena@example.com"
    assert [u["username"] for u in await search("frank@example")] == ["frank"]
    assert await search("nobody-like-this") == []  # the UI offers to invite the address anyway
    assert await search("e") == []  # too short: would list everyone
    assert await search("%") == []  # LIKE wildcards are taken literally


async def test_invite_search_is_for_admins(client: AsyncClient, user_headers: dict) -> None:
    workspace = await new_workspace(client, user_headers)
    url = f"{API}/workspaces/{workspace['id']}/invite-candidates"
    editor = await add_member(client, user_headers, workspace, "gina", "editor")
    stranger = await signed_in(client, "mallory")
    assert (await client.get(url, params={"q": "gina"}, headers=editor)).status_code == 403
    assert (await client.get(url, params={"q": "gina"}, headers=stranger)).status_code == 404


# Conversations in workspaces -------------------------------------------------------------


async def test_chat_needs_current_membership(
    client: AsyncClient, user_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = await new_workspace(client, user_headers)
    viewer = await add_member(client, user_headers, workspace, "victor", "viewer")
    stranger = await signed_in(client, "mallory")

    response = await client.post(
        f"{API}/conversations", json={"workspace_id": workspace["id"]}, headers=stranger
    )
    assert response.status_code == 404
    response = await client.post(
        f"{API}/conversations", json={"workspace_id": workspace["id"]}, headers=viewer
    )
    assert response.status_code == 201, response.text
    conversation = response.json()
    assert conversation["workspace_id"] == workspace["id"]
    listed = await client.get(
        f"{API}/conversations", params={"workspace_id": workspace["id"]}, headers=viewer
    )
    assert [c["id"] for c in listed.json()["items"]] == [conversation["id"]]

    # Removed from the workspace: the next message is refused before anything streams.
    victor = await member_id(client, viewer, workspace, "victor")
    await client.delete(
        f"{API}/workspaces/{workspace['id']}/members/{victor}", headers=user_headers
    )
    response = await client.post(
        f"{API}/conversations/{conversation['id']}/messages",
        json={"content": "Still there?"},
        headers=viewer,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Workspace not found"


async def test_deleting_a_workspace_detaches_its_conversations(
    client: AsyncClient, user_headers: dict
) -> None:
    workspace = await new_workspace(client, user_headers)
    response = await client.post(
        f"{API}/conversations", json={"workspace_id": workspace["id"]}, headers=user_headers
    )
    conversation = response.json()
    await client.delete(f"{API}/workspaces/{workspace['id']}", headers=user_headers)
    detail = await client.get(f"{API}/conversations/{conversation['id']}", headers=user_headers)
    assert detail.json()["workspace_id"] is None


def test_invite_emails_go_to_the_default_queue() -> None:
    router = celery_app.amqp.router
    assert router.route({}, "workspaces.send_invite_email")["queue"].name == "default"
