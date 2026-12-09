"""Application-owned services; connections and inference resources are bounded."""

from app.core.logging_setup import get_logger
from app.v2.providers import GroqProviders, SimulatedProviders
from app.v2.telemetry import TraceSink
from app.v2.workers import NativeWorker


class Services:
    def __init__(self, settings, pipeline, report_generator):
        self.settings = settings
        self.logger = get_logger(__name__)
        for attr in (
            "tts",
            "input_safety",
            "output_safety",
            "memory_store",
            "memory_retrieval",
            "memory_gate",
            "session_manager",
        ):
            setattr(self, attr, getattr(pipeline, attr))
        self.report_generator = report_generator
        self.vad_model = getattr(pipeline.vad, "_model", None)
        self.vad_worker = NativeWorker("v2-vad")
        self.providers = (
            SimulatedProviders() if settings.DEV_MODE else GroqProviders(settings, pipeline.stt)
        )
        self.sink = TraceSink(settings.V2_TRACE_PATH)
        self.sessions = set()

    async def start(self):
        if not self.settings.DEV_MODE:
            await self.providers.validate()

    async def close(self):
        import asyncio

        await asyncio.gather(*(s.close() for s in list(self.sessions)), return_exceptions=True)
        await self.providers.close()
        self.vad_worker.close()
        await asyncio.to_thread(self.sink.close)
