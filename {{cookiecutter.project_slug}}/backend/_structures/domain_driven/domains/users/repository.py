import uuid

from sqlalchemy import case
from sqlmodel import col, func, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.domains.users.models import User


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
