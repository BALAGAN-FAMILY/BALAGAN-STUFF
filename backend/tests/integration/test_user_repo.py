import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.user_repo import UserRepository


async def test_upsert_creates_new_user(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    user = await repo.upsert(telegram_id=100001, username="alice", full_name="Alice")
    assert user.id is not None
    assert user.telegram_id == 100001
    assert user.username == "alice"
    assert not user.is_banned


async def test_upsert_updates_existing_user(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    user1 = await repo.upsert(100002, "old_name", "Old Name")
    user2 = await repo.upsert(100002, "new_name", "New Name")
    assert user1.id == user2.id
    assert user2.username == "new_name"
    assert user2.full_name == "New Name"


async def test_upsert_preserves_is_banned(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    user = await repo.upsert(100003, "bob", "Bob")
    user.is_banned = True
    await repo.save(user)
    # upsert не должен сбросить is_banned
    user_after = await repo.upsert(100003, "bob", "Bob")
    assert user_after.is_banned is True


async def test_get_by_telegram_id_found(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    await repo.upsert(100004, "carol", "Carol")
    user = await repo.get_by_telegram_id(100004)
    assert user is not None
    assert user.telegram_id == 100004


async def test_get_by_telegram_id_not_found(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    result = await repo.get_by_telegram_id(999_999_999)
    assert result is None


async def test_get_returns_user_by_uuid(db_session: AsyncSession) -> None:
    repo = UserRepository(db_session)
    created = await repo.upsert(100005, "dave", "Dave")
    fetched = await repo.get(created.id)
    assert fetched is not None
    assert fetched.telegram_id == 100005
