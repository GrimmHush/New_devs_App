import asyncio
from contextlib import asynccontextmanager
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
import logging
from ..config import settings

logger = logging.getLogger(__name__)


def _to_asyncpg_url(database_url: str) -> str:
    """Normalise a DSN to the asyncpg driver used by our async engine."""
    if database_url.startswith("postgresql+"):
        return database_url
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+asyncpg://", 1)
    return database_url


class DatabasePool:
    def __init__(self):
        self.engine = None
        self.session_factory = None
        self._init_lock = asyncio.Lock()

    async def initialize(self):
        """Initialize the database connection pool (idempotent)."""
        if self.session_factory is not None:
            return

        async with self._init_lock:
            # Another coroutine may have initialized while we waited for the lock.
            if self.session_factory is not None:
                return

            database_url = _to_asyncpg_url(settings.database_url)

            # NOTE: no explicit poolclass here. create_async_engine selects
            # AsyncAdaptedQueuePool; passing the sync QueuePool raises at connect time.
            self.engine = create_async_engine(
                database_url,
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
                pool_timeout=settings.database_pool_timeout,
                pool_pre_ping=True,
                pool_recycle=settings.database_pool_recycle,
                echo=False,
            )

            self.session_factory = async_sessionmaker(
                bind=self.engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )

            logger.info("✅ Database connection pool initialized")

    async def close(self):
        """Close database connections"""
        if self.engine:
            await self.engine.dispose()
            self.engine = None
            self.session_factory = None

    @asynccontextmanager
    async def get_session(self):
        """Yield a database session from the pool."""
        await self.initialize()
        async with self.session_factory() as session:
            yield session


# Global database pool instance
db_pool = DatabasePool()


async def get_db_session():
    """Dependency to get database session"""
    async with db_pool.get_session() as session:
        yield session
