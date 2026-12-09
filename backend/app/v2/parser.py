"""Incremental tags and word-safe clauses, independent of provider chunk boundaries."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.v2.protocol import ACTIONS, EMOTIONS, ProtocolError


@dataclass(frozen=True)
class Item:
    kind: str
    value: str


class SpeechParser:
    def __init__(self, min_chars=24, target_chars=80, max_chars=1000):
        self.min_chars, self.target_chars, self.max_chars = min_chars, target_chars, max_chars
        self.pending = ""
        self.speech = ""
        self.total = 0
        self.emotion_sent = False
        self.action_sent = False

    def feed(self, chunk: str, final=False) -> list[Item]:
        self.total += len(chunk)
        if self.total > self.max_chars:
            raise ProtocolError("MODEL_OUTPUT_LIMIT", "Model output exceeded character budget")
        self.pending += chunk
        out = []
        while self.pending:
            if not self.emotion_sent:
                self.pending = self.pending.lstrip()
                if not self.pending:
                    break
                if self.pending.startswith("["):
                    end = self.pending.find("]")
                    if end == -1:
                        if len(self.pending) > 32 or final:
                            raise ProtocolError("MALFORMED_MODEL_OUTPUT", "Unclosed emotion tag")
                        break
                    emotion = self.pending[1:end].lower().strip()
                    self.pending = self.pending[end + 1 :]
                else:
                    emotion = "neutral"
                out.append(Item("emotion", emotion if emotion in EMOTIONS else "neutral"))
                self.emotion_sent = True
                continue
            char = self.pending[0]
            if char == "<":
                if len(self.pending) == 1 and not final:
                    break
                if not self.pending.startswith("<<"):
                    raise ProtocolError("MALFORMED_MODEL_OUTPUT", "Unexpected markup")
                end = self.pending.find(">>")
                if end == -1:
                    if len(self.pending) > 64 or final:
                        raise ProtocolError("MALFORMED_MODEL_OUTPUT", "Unclosed action tag")
                    break
                action = self.pending[2:end].strip()
                self.pending = self.pending[end + 2 :]
                if action in ACTIONS and not self.action_sent:
                    out.append(Item("action", action))
                    self.action_sent = True
                continue
            if char in "[]>":
                raise ProtocolError("MALFORMED_MODEL_OUTPUT", "Unexpected structured tag")
            self.pending = self.pending[1:]
            self.speech += char
            # Wait for whitespace after punctuation; never cut inside a word.
            if char.isspace():
                text = self.speech.strip()
                if len(text) >= self.min_chars and (
                    text.endswith((".", "!", "?", ";", ":", ",")) or len(text) >= self.target_chars
                ):
                    out.append(Item("clause", text))
                    self.speech = ""
        if final:
            if self.pending:
                raise ProtocolError("MALFORMED_MODEL_OUTPUT", "Incomplete tag")
            if self.speech.strip():
                out.append(Item("clause", self.speech.strip()))
                self.speech = ""
        return out


class SpeechBudget:
    def __init__(self, max_words=16, max_clauses=2, max_sentences=2):
        self.words = self.clauses = self.sentences = 0
        self.max_words, self.max_clauses, self.max_sentences = max_words, max_clauses, max_sentences

    @property
    def exhausted(self):
        return (
            self.words >= self.max_words
            or self.clauses >= self.max_clauses
            or self.sentences >= self.max_sentences
        )

    def take(self, text: str) -> str:
        if self.exhausted:
            return ""
        # Sentence and word limits are enforced even if the provider ignores its prompt.
        sentences = re.split(r"(?<=[.!?])\s+", text.strip())
        text = " ".join(sentences[: self.max_sentences - self.sentences])
        words = text.split()[: self.max_words - self.words]
        result = " ".join(words)
        self.words += len(words)
        self.clauses += bool(result)
        self.sentences += len(re.findall(r"[.!?](?:\s|$)", result))
        return result
