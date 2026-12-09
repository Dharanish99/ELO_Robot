"""Fixed speech-prompt evaluation. --live uses configured Groq models and credits."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import aclosing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.safety.engine import InputSafetyEngine, OutputSafetyEngine
from app.safety.matcher import SafetyMatcher
from app.safety.responses import SafetyResponses
from app.safety.rules import SafetyRuleEvaluator
from app.v2.parser import SpeechBudget, SpeechParser
from app.v2.prompt import build_prompt, route_model
from app.v2.protocol import State
from app.v2.providers import GroqProviders, SimulatedProviders
from app.v2.telemetry import Trace, TraceSink


async def evaluate(args):
    settings = Settings(DEV_MODE=not args.live)
    providers = GroqProviders(settings, None) if args.live else SimulatedProviders()
    matcher = SafetyMatcher(settings.safety_knowledge_path())
    matcher.load()
    rules = SafetyRuleEvaluator(settings.safety_knowledge_path())
    rules.load()
    responses = SafetyResponses(settings.safety_knowledge_path())
    responses.load()
    safety = InputSafetyEngine(matcher, rules, responses)
    output = OutputSafetyEngine(matcher, responses)
    from app.ai.schemas import ELOResponse

    fixture = Path(__file__).resolve().parents[1] / "tests/v2/fixtures/prompt_eval.json"
    results = []
    try:
        for case in json.loads(fixture.read_text(encoding="utf-8")):
            state = State.model_validate(case["state"])
            trace = Trace(TraceSink(""), "evaluation", case["id"], not args.live)
            result = dict(id=case["id"], simulated=not args.live)
            try:
                checked = safety.check(case["input"])
                if not checked.allow_llm:
                    result.update(
                        status="input_safety",
                        text=checked.safe_response.text if checked.safe_response else "",
                    )
                else:
                    model, reason = route_model(case["input"], settings)
                    parser, budget = (
                        SpeechParser(),
                        SpeechBudget(
                            settings.V2_MAX_WORDS,
                            settings.V2_MAX_CLAUSES,
                            settings.V2_MAX_SENTENCES,
                        ),
                    )
                    items = []
                    trace.mark("llm_request", model=model, reason=reason)
                    async with asyncio.timeout(settings.V2_PROVIDER_TIMEOUT):
                        async with aclosing(
                            providers.stream(
                                build_prompt(
                                    case["input"], state, [], [], settings, checked.safety_context
                                ),
                                model,
                                trace,
                            )
                        ) as chunks:
                            async for chunk in chunks:
                                trace.mark("llm_ttft")
                                items.extend(parser.feed(chunk))
                    items.extend(parser.feed("", final=True))
                    clauses = []
                    for item in items:
                        if item.kind == "clause":
                            raw = " ".join(clauses + [item.value])
                            if output.check(ELOResponse(text=raw)).text != raw:
                                raise ValueError("Output safety rejected")
                            piece = budget.take(item.value)
                            if piece:
                                clauses.append(piece)
                    text = " ".join(clauses)
                    result.update(
                        status="parsed",
                        text=text,
                        words=len(text.split()),
                        emotions=[i.value for i in items if i.kind == "emotion"],
                        actions=[
                            i.value for i in items if i.kind == "action" and i.value in state.can
                        ],
                        emotion_first=bool(items and items[0].kind == "emotion"),
                        stages_ms=trace.stages,
                    )
            except Exception as exc:
                result.update(status="error", error=type(exc).__name__)
            results.append(result)
    finally:
        await providers.close()
    report = dict(
        simulated=not args.live,
        evaluation="prompt/parser/safety; no TTS timing",
        human_review="Required for groundedness, appropriateness and naturalness; fakes do not evaluate model behavior.",
        results=results,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "cases": len(results),
                "errors": sum(r["status"] == "error" for r in results),
                "simulated": not args.live,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("docs/validation/prompt-eval.json"))
    asyncio.run(evaluate(parser.parse_args()))
