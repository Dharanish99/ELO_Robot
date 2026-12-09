"""
ELO AI Backend — Structured Logging Setup
Uses structlog for structured, contextual logging.
"""

from __future__ import annotations

import logging
import sys
from contextvars import ContextVar

import structlog

# Per-request context vars
_request_id: ContextVar[str] = ContextVar("request_id", default="")
_session_id: ContextVar[str] = ContextVar("session_id", default="")
_robot_id: ContextVar[str] = ContextVar("robot_id", default="")


def set_request_context(
    request_id: str = "",
    session_id: str = "",
    robot_id: str = "",
) -> None:
    _request_id.set(request_id)
    _session_id.set(session_id)
    _robot_id.set(robot_id)


def _add_request_context(
    logger: object,
    method_name: str,
    event_dict: dict,
) -> dict:
    """Structlog processor: inject request context into every log entry."""
    rid = _request_id.get()
    sid = _session_id.get()
    bid = _robot_id.get()
    if rid:
        event_dict["request_id"] = rid
    if sid:
        event_dict["session_id"] = sid
    if bid:
        event_dict["robot_id"] = bid
    return event_dict


def _sanitize_sensitive(
    logger: object,
    method_name: str,
    event_dict: dict,
) -> dict:
    """Structlog processor: strip sensitive fields from logs."""
    sensitive_keys = {
        "api_key",
        "groq_api_key",
        "robot_device_token",
        "token",
        "password",
        "secret",
        "authorization",
        "audio_bytes",
        "raw_audio",
    }
    for key in list(event_dict.keys()):
        if key.lower() in sensitive_keys:
            event_dict[key] = "[REDACTED]"
    return event_dict


def configure_logging(log_level: str = "INFO", json_logs: bool = False) -> None:
    """Configure structlog and standard library logging."""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        _add_request_context,
        _sanitize_sensitive,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if json_logs:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processor=renderer,
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level.upper())

    # Suppress noisy third-party loggers
    for noisy in ("httpx", "httpcore", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
