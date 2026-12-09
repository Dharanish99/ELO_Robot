"""
ELO AI Backend — Server Entry Point
Run with: python run.py
"""

from __future__ import annotations

import uvicorn
from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=False,
        log_level=settings.LOG_LEVEL.lower(),
        access_log=True,
        ws_max_size=1_048_576,  # Allows a 30s V1 upload; V2 validates 640-byte frames.
        ws_max_queue=4,
    )


if __name__ == "__main__":
    main()
