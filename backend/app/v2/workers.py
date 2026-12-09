"""Keep native inference off the event loop, including after caller cancellation."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial


class NativeWorker:
    def __init__(self, name: str):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self.slot = asyncio.Semaphore(1)

    async def run(self, function, *args, **kwargs):
        await self.slot.acquire()
        try:
            future = asyncio.get_running_loop().run_in_executor(
                self.executor, partial(function, *args, **kwargs)
            )
        except BaseException:
            self.slot.release()
            raise

        def finished(done):
            self.slot.release()
            # A cancelled caller still owns no native result. Retrieve exceptions.
            if not done.cancelled():
                done.exception()

        future.add_done_callback(finished)
        # Shield keeps the permit until the native operation REALLY finishes.
        return await asyncio.shield(future)

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)


class NativeAdapter:
    """Legacy engines expose async methods containing synchronous inference.

    Run the entire coroutine in a dedicated worker event loop. Both V1 and V2
    share this wrapper so they cannot concurrently invoke the same model.
    """

    def __init__(self, engine, name):
        self.engine = engine
        self.worker = NativeWorker(name)

    def __getattr__(self, name):
        return getattr(self.engine, name)

    async def _call(self, method, *args, **kwargs):
        def execute():
            return asyncio.run(method(*args, **kwargs))

        return await self.worker.run(execute)

    async def transcribe(self, *args, **kwargs):
        return await self._call(self.engine.transcribe, *args, **kwargs)

    async def synthesize(self, *args, **kwargs):
        return await self._call(self.engine.synthesize, *args, **kwargs)

    async def transcribe_local_v2(self, audio):
        from app.audio.models import TranscriptionResult

        async def transcribe():
            # Requested V2 order: faster-whisper first, Moonshine next.
            for engine in (self.engine.fallback, self.engine.primary):
                if not engine.is_available:
                    continue
                result = await engine.transcribe(audio)
                if not result.error:
                    result.fallback_used = True
                    return result
            return TranscriptionResult(text="", engine="error", error="Local STT unavailable")

        return await self._call(transcribe)

    def close(self):
        self.worker.close()
