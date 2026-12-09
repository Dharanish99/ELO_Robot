"""
ELO AI Backend — Database Layer
SQLAlchemy async with SQLite + FTS5 for memory retrieval.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.logging_setup import get_logger

logger = get_logger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# Table Models
# ─────────────────────────────────────────────────────────────────────────────

class SessionRecord(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    robot_id: Mapped[str] = mapped_column(String(100), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    mode: Mapped[str] = mapped_column(String(50), default="INTERACTING")
    report_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TurnRecord(Base):
    __tablename__ = "turns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime)
    speaker: Mapped[str] = mapped_column(String(10))  # "child" or "elo"
    text: Mapped[str] = mapped_column(Text)
    emotion: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    intent: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    topics_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vocabulary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stt_engine: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    stt_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    llm_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    tts_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False)
    safety_action: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)


class RobotEventRecord(Base):
    __tablename__ = "robot_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class MemoryRecord(Base):
    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    robot_id: Mapped[str] = mapped_column(String(100), index=True)
    type: Mapped[str] = mapped_column(String(50), index=True)
    content: Mapped[str] = mapped_column(Text)
    importance: Mapped[float] = mapped_column(Float, default=0.5)
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    privacy: Mapped[str] = mapped_column(String(20), default="session")
    source: Mapped[str] = mapped_column(String(50), default="conversation")


class ReportRecord(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    questions_count: Mapped[int] = mapped_column(Integer, default=0)
    topics_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vocabulary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    emotion_summary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    movement_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    safety_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    llm_summary_used: Mapped[bool] = mapped_column(Boolean, default=False)
    mood: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)


# ─────────────────────────────────────────────────────────────────────────────
# Engine & Session Factory
# ─────────────────────────────────────────────────────────────────────────────

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("Database not initialized. Call init_database() first.")
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_database() first.")
    return _session_factory


async def get_db_session() -> AsyncSession:
    """Dependency for FastAPI routes."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def init_database(database_url: str) -> None:
    """Initialize the database engine, create tables, and set up FTS5."""
    global _engine, _session_factory

    logger.info("Initializing database", url=database_url.split("///")[-1])

    _engine = create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False},
    )

    # Enable WAL mode for better concurrent reads
    @event.listens_for(_engine.sync_engine, "connect")
    def set_sqlite_pragma(dbapi_conn: Any, _: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    _session_factory = async_sessionmaker(
        _engine,
        expire_on_commit=False,
        class_=AsyncSession,
    )

    # Create all ORM tables
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Create FTS5 virtual table for memory search
    async with _engine.begin() as conn:
        await conn.execute(text("""
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
            USING fts5(
                id UNINDEXED,
                content,
                type,
                content='memories',
                content_rowid='rowid'
            )
        """))

        # Triggers to keep FTS in sync
        await conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS memories_ai
            AFTER INSERT ON memories BEGIN
                INSERT INTO memories_fts(rowid, id, content, type)
                VALUES (new.rowid, new.id, new.content, new.type);
            END
        """))
        await conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS memories_ad
            AFTER DELETE ON memories BEGIN
                INSERT INTO memories_fts(memories_fts, rowid, id, content, type)
                VALUES ('delete', old.rowid, old.id, old.content, old.type);
            END
        """))
        await conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS memories_au
            AFTER UPDATE ON memories BEGIN
                INSERT INTO memories_fts(memories_fts, rowid, id, content, type)
                VALUES ('delete', old.rowid, old.id, old.content, old.type);
                INSERT INTO memories_fts(rowid, id, content, type)
                VALUES (new.rowid, new.id, new.content, new.type);
            END
        """))

    logger.info("Database initialized successfully")


async def close_database() -> None:
    """Close the database engine on shutdown."""
    global _engine
    if _engine is not None:
        await _engine.dispose()
        logger.info("Database connection closed")
