"""
ELO AI Backend — Memory Store
CRUD operations for the memories table + FTS5 search.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import MemoryRecord, get_session_factory
from app.core.logging_setup import get_logger

logger = get_logger(__name__)

ALLOWED_MEMORY_TYPES = {
    "preference",
    "interest",
    "learning_fact",
    "conversation_fact",
    "vocabulary",
    "goal",
    "personality_note",
    "parent_instruction",
}


class MemoryStore:
    """
    Async memory store backed by SQLite.
    FTS5 full-text search is used for retrieval.
    """

    async def write(self, robot_id: str, candidate: dict) -> Optional[MemoryRecord]:
        """
        Persist a memory candidate to the database.
        candidate must have: type, content, importance
        Returns the created record or None if validation fails.
        """
        mem_type = candidate.get("type", "")
        content = candidate.get("content", "").strip()
        importance = float(candidate.get("importance", 0.5))

        if mem_type not in ALLOWED_MEMORY_TYPES:
            logger.warning("Invalid memory type rejected", type=mem_type)
            return None

        if not content or len(content) > 500:
            logger.warning("Memory content empty or too long", length=len(content))
            return None

        record = MemoryRecord(
            id=str(uuid.uuid4()),
            robot_id=robot_id,
            type=mem_type,
            content=content,
            importance=min(max(importance, 0.0), 1.0),
            confidence=candidate.get("confidence", 0.8),
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            privacy=candidate.get("privacy", "session"),
            source=candidate.get("source", "conversation"),
        )

        factory = get_session_factory()
        async with factory() as session:
            session.add(record)
            await session.commit()
            logger.debug(
                "Memory written",
                id=record.id,
                type=mem_type,
                robot_id=robot_id,
            )
            return record

    async def get_by_id(self, memory_id: str) -> Optional[MemoryRecord]:
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(MemoryRecord).where(MemoryRecord.id == memory_id)
            )
            return result.scalar_one_or_none()

    async def update_last_used(self, memory_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(
                update(MemoryRecord)
                .where(MemoryRecord.id == memory_id)
                .values(last_used_at=datetime.now(timezone.utc))
            )
            await session.commit()

    async def delete(self, memory_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(MemoryRecord).where(MemoryRecord.id == memory_id)
            )
            record = result.scalar_one_or_none()
            if record:
                await session.delete(record)
                await session.commit()
