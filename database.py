from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event
from config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_sessionmaker = None


def _set_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA cache_size=-8000")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute("PRAGMA mmap_size=268435456")
    cursor.close()


async def init_db():
    global _engine, _sessionmaker
    settings = get_settings()
    _engine = create_async_engine(
        f"sqlite+aiosqlite:///{settings.db_path}",
        echo=False,
        connect_args={"check_same_thread": False},
    )
    event.listen(_engine.sync_engine, "connect", _set_pragma)
    _sessionmaker = async_sessionmaker(_engine, class_=AsyncSession, expire_on_commit=False)


async def get_session():
    if _sessionmaker is None:
        await init_db()
    async with _sessionmaker() as session:
        yield session


from contextlib import asynccontextmanager


async def create_tables():
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@asynccontextmanager
async def db_session():
    if _sessionmaker is None:
        await init_db()
    async with _sessionmaker() as session:
        yield session
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
