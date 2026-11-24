# worker/database.py

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from worker.config import get_settings

DATABASE_URL = get_settings().DATABASE_URL
SQL_ECHO = get_settings().SQL_ECHO

engine: AsyncEngine | None = None
async_session: async_sessionmaker[AsyncSession] | None = None


async def init_db() -> None:
    """
    Initializes the database connection and creates the necessary tables.
    """
    global engine, async_session
    if engine is None:
        asyncpg_url = DATABASE_URL
        if asyncpg_url.startswith("postgres://"):
            asyncpg_url = asyncpg_url.replace("postgres://", "postgresql+asyncpg://", 1)
        elif asyncpg_url.startswith("postgresql://"):
            asyncpg_url = asyncpg_url.replace(
                "postgresql://", "postgresql+asyncpg://", 1
            )
        engine_options = {"echo": SQL_ECHO}
        if "sslmode=require" in asyncpg_url or "aivencloud.com" in asyncpg_url:
            engine_options["connect_args"] = {"ssl": "require"}
        engine = create_async_engine(asyncpg_url, **engine_options)
    if async_session is None:
        async_session = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )

    async def _create_tables() -> None:
        async with engine.begin() as conn:  # type: ignore
            await conn.run_sync(SQLModel.metadata.create_all)

    await _create_tables()


async def close_db() -> None:
    """
    Closes the database connection and disposes of the engine.
    """
    if engine:
        await engine.dispose()


async def get_async_session() -> AsyncGenerator[AsyncSession]:
    """
    Provides an asynchronous database session for use in FastAPI routes.
    """
    if async_session is None:
        raise RuntimeError("Database session is not initialized. Call init_db() first.")

    async with async_session() as session:
        yield session


def get_session() -> AsyncSession:
    """
    Provides an asynchronous database session for use in FastAPI routes.
    """
    if async_session is None:
        raise RuntimeError("Database session is not initialized. Call init_db() first.")

    return async_session()
