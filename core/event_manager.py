"""Assistant state definitions and lightweight UI/core event signals."""

from __future__ import annotations

from enum import Enum


class AssistantState(str, Enum):
    """Operational states visualized by the central JARVIS AI core."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    PAUSED = "PAUSED"
    MUTED = "MUTED"


class EventManager:
    """Event bus placeholder for multi-module orchestration (expanded in Phase 8)."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list] = {}

    def subscribe(self, event_name: str, handler) -> None:
        self._subscribers.setdefault(event_name, []).append(handler)

    def emit(self, event_name: str, payload: object = None) -> None:
        for handler in self._subscribers.get(event_name, []):
            handler(payload)
