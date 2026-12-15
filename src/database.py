import logging
from typing import AsyncGenerator, Dict, Any
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.orm import declarative_base

from src.config import get_settings

logger = logging.getLogger("opsbrain.database")

settings = get_settings()

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.SQLALCHEMY_ECHO,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Workers process jobs for every organization and must not inherit the request
# role.  The connection string is intentionally separate and lazily initialized
# so the API process never needs or opens a BYPASSRLS worker connection.
_worker_engine = None
_worker_session_factory = None


def get_worker_engine():
    """Lazily initialize and return the dedicated worker engine."""
    global _worker_engine
    if _worker_engine is None:
        worker_url = get_settings().WORKER_DATABASE_URL
        if not worker_url:
            raise RuntimeError(
                "WORKER_DATABASE_URL must be configured for worker sessions"
            )
        _worker_engine = create_async_engine(
            worker_url,
            echo=get_settings().SQLALCHEMY_ECHO,
            pool_pre_ping=True,
        )
    return _worker_engine


class _LazyWorkerEngineProxy:
    """Proxy so tests/conftest can dispose worker_engine without API startup init."""

    def __getattr__(self, name: str) -> Any:
        return getattr(get_worker_engine(), name)

    async def dispose(self) -> None:
        if _worker_engine is not None:
            await _worker_engine.dispose()


worker_engine = _LazyWorkerEngineProxy()


def WorkerAsyncSessionLocal() -> AsyncSession:
    """Return a new AsyncSession bound to the dedicated worker engine."""
    global _worker_session_factory
    if _worker_session_factory is None:
        _worker_session_factory = async_sessionmaker(
            bind=get_worker_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autocommit=False,
            autoflush=False,
        )
    return _worker_session_factory()

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)

Base = declarative_base(metadata=metadata)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for providing database sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def check_database_readiness() -> Dict[str, Any]:
    """Check connectivity to PostgreSQL and verify pgvector extension readiness."""
    readiness: Dict[str, Any] = {
        "connected": False,
        "pgvector_ready": False,
        "error": None,
    }

    try:
        async with engine.connect() as conn:
            # 1. Verify connection
            await conn.execute(text("SELECT 1"))
            readiness["connected"] = True

            # 2. Verify pgvector extension
            result = await conn.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            )
            extension_row = result.fetchone()
            if extension_row and extension_row[0] == "vector":
                readiness["pgvector_ready"] = True
            else:
                readiness["error"] = "pgvector extension is not activated in database"
                logger.warning(readiness["error"])

    except Exception as exc:
        readiness["error"] = "database_unavailable"
        logger.error("Database readiness check failed (%s)", type(exc).__name__)

    return readiness
