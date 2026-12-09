import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from app.config import Settings
from app.core.logging_setup import get_logger
from app.safety.engine import InputSafetyEngine, OutputSafetyEngine
from app.safety.matcher import SafetyMatcher
from app.safety.responses import SafetyResponses
from app.safety.rules import SafetyRuleEvaluator
from app.tts.dev_fake import FakeTTS
from app.v2.providers import SimulatedProviders
from app.v2.workers import NativeWorker


class MemorySink:
    def __init__(self):
        self.records = []

    def write(self, row):
        self.records.append(row)


class Socket:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)

    async def send_bytes(self, message):
        self.messages.append(message)


@pytest.fixture
def frame():
    return (np.sin(np.arange(320) * 2 * np.pi * 220 / 16000) * 6000).astype("<i2").tobytes()


@pytest.fixture
async def services(safety_knowledge_path):
    matcher = SafetyMatcher(safety_knowledge_path)
    matcher.load()
    responses = SafetyResponses(safety_knowledge_path)
    responses.load()
    rules = SafetyRuleEvaluator(safety_knowledge_path)
    rules.load()
    result = SimpleNamespace(
        settings=Settings(DEV_MODE=True, V2_TRACE_PATH="", V2_PROVIDER_TIMEOUT=0.5),
        providers=SimulatedProviders(),
        tts=FakeTTS(),
        input_safety=InputSafetyEngine(matcher, rules, responses),
        output_safety=OutputSafetyEngine(matcher, responses),
        vad_model=None,
        vad_worker=NativeWorker("test-vad"),
        sink=MemorySink(),
        memory_retrieval=SimpleNamespace(retrieve_relevant=AsyncMock(return_value=[])),
        memory_store=SimpleNamespace(write=AsyncMock()),
        memory_gate=SimpleNamespace(filter_candidates=lambda x: x),
        session_manager=SimpleNamespace(
            create_session=AsyncMock(return_value="stored-session"),
            add_turn=AsyncMock(),
            end_session=AsyncMock(),
            _sessions={},
        ),
        report_generator=SimpleNamespace(generate=AsyncMock()),
        logger=get_logger("test.v2"),
    )
    yield result
    result.vad_worker.close()


async def until(predicate, timeout=2):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.001)
