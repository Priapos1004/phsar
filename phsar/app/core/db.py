from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

DATABASE_URL = (
    f"postgresql+asyncpg://{settings.DB_USER}:{settings.DB_PASSWORD}@{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_NAME}"
)

# pool_pre_ping: a database restart, which every release brings, leaves each pooled connection
# dead. Without the ping, the request that draws the first one fails, and only then does
# SQLAlchemy discard the rest; with it, a dead one is replaced at checkout, and only a request
# in flight across the restart fails. It costs three round trips per checkout: SQLAlchemy's
# asyncpg adapter pings inside a BEGIN and ROLLBACK.
engine = create_async_engine(DATABASE_URL, echo=settings.DEBUG, pool_pre_ping=True)

# async_sessionmaker rather than sessionmaker(class_=AsyncSession): the latter's
# TypeVar is bound to Session, which AsyncSession does not subclass, so every
# `async with async_session_maker()` would hand back a session of unknown type.
async_session_maker = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    """Declarative root for every model.

    A real class rather than `declarative_base()`, which is annotated `-> Any`:
    every model would inherit that fallback, `Mapped[...]` annotations would carry
    no information, and a DAO generic could not tell a Media from a Ratings.
    """
