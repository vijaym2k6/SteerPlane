"""
SteerPlane API — Database Connection

SQLAlchemy engine and session factory.
Supports both SQLite (default) and PostgreSQL.

To switch to PostgreSQL, set the environment variable:
    DATABASE_URL=postgresql://user:password@localhost:5432/steerplane

SQLite is the default for easy local development.
"""

import functools
import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from .url import resolve_database_url

# Database URL — defaults to SQLite, easily swappable to PostgreSQL
# PostgreSQL: postgresql://steerplane:<your-password>@localhost:5432/steerplane
# SQLite:     sqlite:///./steerplane.db
DATABASE_URL = resolve_database_url(os.getenv("DATABASE_URL", "sqlite:///./steerplane.db"))

# For SQLite, we need check_same_thread=False
connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    echo=False,
    # PostgreSQL-specific: pool size for production
    pool_size=10 if DATABASE_URL.startswith("postgresql") else 5,
    max_overflow=20 if DATABASE_URL.startswith("postgresql") else 0,
    # The gateway runs on one event loop: waiting long for a connection would
    # hold up every other call too.
    pool_timeout=5,
)

if DATABASE_URL.startswith("sqlite") and ":memory:" not in DATABASE_URL:

    @event.listens_for(engine, "connect")
    def _sqlite_wal(dbapi_connection, _record):
        # WAL lets reads run while a write commits, and synchronous=NORMAL skips
        # the per-commit disk flush (the default costs ~10 ms per gateway request
        # on Windows). A crash of the app loses nothing; a power cut can lose
        # the last commits. Use PostgreSQL for production.
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db():
    """Bring the database schema up to the latest Alembic revision.

    Migrations are the single source of truth for the schema. We deliberately do
    NOT use ``Base.metadata.create_all()`` here: create_all() creates missing
    *tables* but never missing *columns*, so a database first built by an older
    create_all() (before a column was added) silently diverges from the models
    and 500s at query time (e.g. ``no such column: runs.api_key_id``). Running
    ``alembic upgrade head`` instead applies every pending migration, so a fresh
    database is built in full and an existing one is brought current — the same
    path the Docker ``entrypoint.sh`` already uses. It is idempotent: on a DB
    that is already at head this is a no-op.
    """
    from alembic import command
    from alembic.config import Config

    # database.py lives at api/app/db/database.py -> parents[2] is api/.
    api_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(api_root / "alembic.ini"))
    # Pin script_location and URL to absolute/current values so the upgrade
    # works regardless of the process's current working directory.
    cfg.set_main_option("script_location", str(api_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", DATABASE_URL)
    command.upgrade(cfg, "head")


def release_connection(db) -> None:
    """Hand this session's connection back to the pool before a long wait.

    A model can take a minute to answer. A request that kept its connection
    meanwhile would, with enough others doing the same, leave none for anyone. What was read stays usable, and the next
    query takes a connection again by itself.
    """
    keep = db.expire_on_commit
    db.expire_on_commit = False
    try:
        db.commit()
    finally:
        db.expire_on_commit = keep


def frees_connection(route):
    """For async routes on the hot path: hold a connection only while using it.

    The body is read before anything takes a connection, since a slow upload
    would keep one. It is given back before the reply is sent, since the row
    written after the reply needs one itself: with enough calls finishing
    together, each would wait for the others.
    """

    @functools.wraps(route)
    async def wrapped(*args, **kwargs):
        request = kwargs.get("request") or next((a for a in args if isinstance(a, Request)), None)
        if request is not None:
            await request.body()
        response = await route(*args, **kwargs)
        db = kwargs.get("db") or next((a for a in args if isinstance(a, Session)), None)
        if db is not None:
            release_connection(db)
        return response

    return wrapped


def get_db():
    """Dependency injection for FastAPI routes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
