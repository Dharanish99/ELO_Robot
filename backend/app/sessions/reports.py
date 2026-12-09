"""
ELO AI Backend — Report Generator
Deterministic report generation from session turns and events.
Optional LLM summary (disabled by default).
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import (
    ReportRecord,
    SessionRecord,
    TurnRecord,
    RobotEventRecord,
    get_session_factory,
)
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)


def _most_common_emotion(emotion_counts: Counter) -> Optional[str]:
    if not emotion_counts:
        return None
    return emotion_counts.most_common(1)[0][0]


def _build_deterministic_summary(
    duration_minutes: float,
    turn_count: int,
    question_count: int,
    top_topics: List[str],
    top_vocabulary: List[str],
    mood: Optional[str],
) -> str:
    """Build a human-readable summary without LLM."""
    lines = []

    if duration_minutes >= 1:
        lines.append(f"ELO spent {duration_minutes:.0f} minutes interacting with the child.")
    else:
        lines.append("ELO had a brief interaction with the child.")

    if top_topics:
        topic_str = ", ".join(top_topics[:3])
        lines.append(f"The conversation focused mainly on {topic_str}.")

    if question_count > 0 and top_vocabulary:
        vocab_str = ", ".join(f'"{v}"' for v in top_vocabulary[:3])
        lines.append(
            f"The child asked {question_count} question(s) and "
            f"encountered {len(top_vocabulary)} new vocabulary term(s): {vocab_str}."
        )
    elif question_count > 0:
        lines.append(f"The child asked {question_count} question(s).")

    if mood:
        lines.append(f"ELO's overall mood during the session was {mood}.")

    return " ".join(lines)


class ReportGenerator:
    """
    Generates session reports deterministically from stored turns and events.
    Optional LLM summary call (one per session, disabled by default).
    """

    def __init__(
        self,
        llm_summary_enabled: bool = False,
        llm_client=None,
    ) -> None:
        self.llm_summary_enabled = llm_summary_enabled
        self._llm_client = llm_client

    async def generate(self, session_id: str) -> Optional[str]:
        """
        Generate and persist a report for the completed session.
        Returns the report_id or None on failure.
        """
        t0 = datetime.now(timezone.utc)
        logger.info("Generating report", session_id=session_id)

        factory = get_session_factory()

        try:
            async with factory() as db:
                # ── Load session ───────────────────────────────────────────────
                session_result = await db.execute(
                    select(SessionRecord).where(SessionRecord.id == session_id)
                )
                session = session_result.scalar_one_or_none()
                if not session:
                    logger.error("Session not found for report", session_id=session_id)
                    return None

                # ── Load turns ─────────────────────────────────────────────────
                turns_result = await db.execute(
                    select(TurnRecord)
                    .where(TurnRecord.session_id == session_id)
                    .order_by(TurnRecord.timestamp)
                )
                turns = turns_result.scalars().all()

                # ── Load robot events ──────────────────────────────────────────
                events_result = await db.execute(
                    select(RobotEventRecord)
                    .where(RobotEventRecord.session_id == session_id)
                )
                events = events_result.scalars().all()

            # ── Aggregate deterministically ────────────────────────────────────
            duration_seconds = session.duration_seconds or 0.0
            duration_minutes = duration_seconds / 60.0

            elo_turns = [t for t in turns if t.speaker == "elo"]
            child_turns = [t for t in turns if t.speaker == "child"]

            # Topics
            all_topics: List[str] = []
            for t in elo_turns:
                if t.topics_json:
                    try:
                        all_topics.extend(json.loads(t.topics_json))
                    except Exception:
                        pass
            topic_counts = Counter(all_topics)
            top_topics = [t for t, _ in topic_counts.most_common(10)]

            # Vocabulary
            all_vocab: List[str] = []
            for t in elo_turns:
                if t.vocabulary_json:
                    try:
                        all_vocab.extend(json.loads(t.vocabulary_json))
                    except Exception:
                        pass
            vocab_counts = Counter(all_vocab)
            top_vocabulary = list(dict.fromkeys(all_vocab))[:10]  # unique, preserve order

            # Emotions
            emotion_list = [t.emotion for t in elo_turns if t.emotion]
            emotion_counts = Counter(emotion_list)
            mood = _most_common_emotion(emotion_counts)

            # Questions
            question_count = sum(1 for t in child_turns if "?" in t.text)

            # Safety events
            safety_turns = [t for t in turns if t.safety_action]
            safety_summary = {
                "total_safety_events": len(safety_turns),
                "actions": dict(Counter(t.safety_action for t in safety_turns if t.safety_action)),
            }

            # Movement events
            obstacle_count = sum(
                1 for e in events if e.event_type in ("obstacle_detected", "obstacle_avoidance")
            )
            follow_events = sum(
                1 for e in events if e.event_type in ("follow_started", "follow_stopped")
            )
            movement_summary = {
                "obstacle_count": obstacle_count,
                "follow_start_stop_pairs": follow_events // 2,
            }

            # Emotion timeline
            emotion_timeline = [
                {"emotion": t.emotion, "timestamp": t.timestamp.isoformat()}
                for t in elo_turns
                if t.emotion and t.timestamp
            ]

            # ── Build deterministic summary ────────────────────────────────────
            summary_text = _build_deterministic_summary(
                duration_minutes=duration_minutes,
                turn_count=len(turns),
                question_count=question_count,
                top_topics=top_topics,
                top_vocabulary=top_vocabulary,
                mood=mood,
            )
            llm_summary_used = False

            # ── Optional LLM summary ───────────────────────────────────────────
            if self.llm_summary_enabled and self._llm_client is not None:
                try:
                    llm_summary = await self._generate_llm_summary(
                        duration_minutes=duration_minutes,
                        question_count=question_count,
                        top_topics=top_topics,
                        top_vocabulary=top_vocabulary,
                        mood=mood,
                    )
                    if llm_summary:
                        summary_text = llm_summary
                        llm_summary_used = True
                except Exception as exc:
                    logger.error(
                        "LLM report summary failed, using deterministic fallback",
                        error=str(exc),
                    )

            # ── Persist report ─────────────────────────────────────────────────
            report_id = str(uuid.uuid4())
            async with factory() as db:
                report = ReportRecord(
                    id=report_id,
                    session_id=session_id,
                    summary=summary_text,
                    questions_count=question_count,
                    topics_json=json.dumps(top_topics),
                    vocabulary_json=json.dumps(top_vocabulary),
                    emotion_summary_json=json.dumps(dict(emotion_counts)),
                    movement_json=json.dumps(movement_summary),
                    safety_json=json.dumps(safety_summary),
                    generated_at=datetime.now(timezone.utc),
                    llm_summary_used=llm_summary_used,
                    mood=mood,
                )
                db.add(report)
                await db.commit()

            latency_ms = (datetime.now(timezone.utc) - t0).total_seconds() * 1000
            metrics().record_latency("report_generation_ms", latency_ms)
            logger.info(
                "Report generated",
                report_id=report_id,
                session_id=session_id,
                llm_used=llm_summary_used,
            )
            return report_id

        except Exception as exc:
            logger.error(
                "Report generation failed",
                session_id=session_id,
                error=str(exc),
            )
            return None

    async def _generate_llm_summary(
        self,
        duration_minutes: float,
        question_count: int,
        top_topics: List[str],
        top_vocabulary: List[str],
        mood: Optional[str],
    ) -> Optional[str]:
        """
        One optional LLM call for a natural-language summary.
        Strict token limit. Failure does not break report generation.
        """
        from app.ai.schemas import ELOResponse  # noqa: PLC0415

        context = (
            f"Session duration: {duration_minutes:.0f} minutes. "
            f"Questions asked: {question_count}. "
            f"Main topics: {', '.join(top_topics[:3]) or 'general conversation'}. "
            f"New vocabulary: {', '.join(top_vocabulary[:3]) or 'none'}. "
            f"Dominant mood: {mood or 'neutral'}."
        )

        messages = [
            {
                "role": "system",
                "content": (
                    "You are a helpful assistant writing a brief parent-friendly summary "
                    "of a child's conversation session with ELO, a companion robot. "
                    "Write 2–3 sentences. Be warm, specific, and encouraging. "
                    "Do not repeat the word 'ELO' more than once."
                ),
            },
            {"role": "user", "content": f"Summarize this session:\n{context}"},
        ]

        try:
            import groq  # noqa: PLC0415
            # Use raw completion for report summary — not ELOResponse format
            response = await self._llm_client._client.chat.completions.create(
                model=self._llm_client.model,
                messages=messages,
                max_tokens=150,
                temperature=0.5,
            )
            return response.choices[0].message.content.strip()
        except Exception as exc:
            logger.error("LLM summary API call failed", error=str(exc))
            return None
