"""The development seed's users: `make dev` runs it on every start, so it must be idempotent."""

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.core.db import SessionLocal, engine
from app.seed import DEMO_PASSWORD, SEED_USER_COUNT, seed_people, seed_users
from tests.conftest import API, bearer, login

pytestmark = pytest.mark.anyio


def test_seed_people_are_unique_and_always_the_same() -> None:
    people = seed_people()
    assert len(people) == SEED_USER_COUNT == len({username for username, _ in people})
    assert people[0] == ("ava.chen", "Ava Chen")
    assert seed_people() == people


async def test_seed_users_adds_them_once_with_personal_workspaces(client: AsyncClient) -> None:
    async with SessionLocal() as session:
        assert await seed_users(session) == SEED_USER_COUNT
    async with SessionLocal() as session:
        assert await seed_users(session) == 0

    async with engine.connect() as connection:
        users = (await connection.execute(text("SELECT count(*) FROM users"))).scalar_one()
        personal = (
            await connection.execute(text("SELECT count(*) FROM workspaces WHERE is_personal"))
        ).scalar_one()
    assert users == personal == SEED_USER_COUNT

    headers = bearer(await login(client, "ava.chen", DEMO_PASSWORD))
    me = (await client.get(f"{API}/users/me", headers=headers)).json()
    assert (me["email"], me["full_name"], me["is_verified"]) == (
        "ava.chen@example.com",
        "Ava Chen",
        True,
    )
