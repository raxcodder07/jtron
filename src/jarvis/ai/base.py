"""Core AI provider interfaces and shared types."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, runtime_checkable


class TaskKind(str, Enum):
    CHAT = "chat"
    REASONING = "reasoning"
    CODING = "coding"
    LIGHTWEIGHT = "lightweight"
    RESEARCH = "research"
    PLANNING = "planning"


@dataclass(slots=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(slots=True)
class StreamChunk:
    text: str = ""
    reasoning: str = ""
    model: str = ""
    provider: str = ""
    done: bool = False


@dataclass(slots=True)
class ModelInfo:
    id: str
    provider: str  # "nvidia" | "ollama"
    local: bool = False
    size_bytes: int | None = None
    recommended_role: str = ""


@dataclass(slots=True)
class ProviderHealth:
    provider: str
    available: bool
    latency_ms: float | None = None
    model_count: int = 0
    error: str = ""
    details: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class AIProvider(Protocol):
    name: str
    is_local: bool

    async def health(self) -> ProviderHealth: ...

    async def list_models(self, refresh: bool = False) -> list[ModelInfo]: ...

    def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> AsyncIterator[StreamChunk]: ...

    async def chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> str: ...
