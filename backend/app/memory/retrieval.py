"""
ELO AI Backend — Memory Retrieval
FTS5 BM25 search for relevant memories with budget enforcement.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import MemoryRecord, get_session_factory
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)


class MemoryRetrieval:
    """
    Retrieves relevant memories using FTS5 BM25 full-text search.
    Enforces item count and character budget limits.
    """

    async def retrieve_relevant(
        self,
        query: str,
        robot_id: str,
        limit: int = 5,
        max_chars: int = 1500,
    ) -> List[dict]:
        """
        Retrieve at most `limit` memories relevant to the query,
        within the `max_chars` character budget.

        Returns list of dicts with memory fields.
        """
        if not query or not query.strip():
            return []

        tokens = re.findall(r"\b\w+\b", query)
        if not tokens:
            return []

        t0 = datetime.now(timezone.utc)
        factory = get_session_factory()

        try:
            async with factory() as session:
                # FTS5 BM25 search: sanitize tokens into OR query to avoid syntax errors
                fts_query = " OR ".join(f'"{t}"' for t in tokens)
                sql = text("""
                    SELECT m.id, m.type, m.content, m.importance, m.confidence,
                           m.created_at, m.last_used_at, m.privacy, m.source
                    FROM memories m
                    INNER JOIN memories_fts f ON m.id = f.id
                    WHERE f.content MATCH :query
                    AND m.robot_id = :robot_id
                    ORDER BY bm25(memories_fts) ASC, m.importance DESC
                    LIMIT :limit
                """)

                result = await session.execute(
                    sql,
                    {"query": fts_query, "robot_id": robot_id, "limit": limit * 2},
                )
                rows = result.fetchall()

        except Exception as exc:
            logger.error("Memory FTS retrieval failed", error=str(exc))
            # Fall back to recency-based retrieval
            return await self._retrieve_by_recency(robot_id, limit, max_chars)

        memories = []
        total_chars = 0

        for row in rows:
            mem_dict = {
                "id": row[0],
                "type": row[1],
                "content": row[2],
                "importance": row[3],
                "confidence": row[4],
            }

            content_len = len(mem_dict["content"])
            if total_chars + content_len > max_chars:
                break

            memories.append(mem_dict)
            total_chars += content_len

            if len(memories) >= limit:
                break

        metrics().increment("memory_retrievals")
        logger.debug(
            "Memory retrieval complete",
            query_length=len(query),
            memories_found=len(memories),
            total_chars=total_chars,
        )

        return memories

    async def _retrieve_by_recency(
        self,
        robot_id: str,
        limit: int,
        max_chars: int,
    ) -> List[dict]:
        """Fallback: retrieve most recently created memories."""
        factory = get_session_factory()
        try:
            async with factory() as session:
                sql = text("""
                    SELECT id, type, content, importance, confidence
                    FROM memories
                    WHERE robot_id = :robot_id
                    ORDER BY importance DESC, created_at DESC
                    LIMIT :limit
                """)
                result = await session.execute(sql, {"robot_id": robot_id, "limit": limit})
                rows = result.fetchall()

            memories = []
            total_chars = 0
            for row in rows:
                mem_dict = {
                    "id": row[0],
                    "type": row[1],
                    "content": row[2],
                    "importance": row[3],
                    "confidence": row[4],
                }
                content_len = len(mem_dict["content"])
                if total_chars + content_len > max_chars:
                    break
                memories.append(mem_dict)
                total_chars += content_len

            return memories
        except Exception as exc:
            logger.error("Memory recency fallback failed", error=str(exc))
            return []
