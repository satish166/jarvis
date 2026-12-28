"""Session conversation memory and atomic JSON persistence for JARVIS."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from config.settings import CONVERSATIONS_DIR, ensure_data_dirs

logger = logging.getLogger("jarvis.conversation")


@dataclass(frozen=True)
class ConversationTurn:
    """Single message turn in a JARVIS conversation session."""

    role: str
    content: str
    timestamp: str
    provider: str = ""
    model: str = ""
    fallback_used: bool = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _new_session_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    return f"session_{stamp}_{suffix}"


@dataclass
class ConversationMemory:
    """Manages multi-turn session context with bounded LLM window and JSON persistence."""

    conversations_dir: Path = field(default_factory=lambda: CONVERSATIONS_DIR)
    max_window_messages: int = 20
    session_id: str = field(default_factory=_new_session_id)
    created_at: str = field(default_factory=_utc_now_iso)
    turns: list[ConversationTurn] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.conversations_dir.mkdir(parents=True, exist_ok=True)
        self.max_window_messages = max(2, int(self.max_window_messages))

    @property
    def session_path(self) -> Path:
        return self.conversations_dir / f"{self.session_id}.json"

    def add_user_message(self, content: str, persist: bool = True) -> ConversationTurn:
        """Append a user message and optionally persist the session."""
        turn = ConversationTurn(role="user", content=content.strip(), timestamp=_utc_now_iso())
        self.turns.append(turn)
        if persist:
            self.save()
        return turn

    def add_assistant_message(
        self,
        content: str,
        provider: str = "",
        model: str = "",
        fallback_used: bool = False,
        persist: bool = True,
    ) -> ConversationTurn:
        """Append an assistant reply and optionally persist the session."""
        turn = ConversationTurn(
            role="assistant",
            content=content.strip(),
            timestamp=_utc_now_iso(),
            provider=provider,
            model=model,
            fallback_used=fallback_used,
        )
        self.turns.append(turn)
        if persist:
            self.save()
        return turn

    def pop_last_turn_if_user(self) -> None:
        """Rollback trailing dangling user turn if inference aborted cleanly."""
        if self.turns and self.turns[-1].role == "user":
            self.turns.pop()
            self.save()

    def get_window_turns(self, exclude_last: bool = False) -> list[ConversationTurn]:
        """Return bounded recent turns for prompt construction."""
        source = self.turns[:-1] if exclude_last and self.turns else self.turns
        if len(source) <= self.max_window_messages:
            return list(source)
        return list(source[-self.max_window_messages :])

    def clear(self, start_new_session: bool = True) -> None:
        """Reset in-memory history and optionally roll to a fresh session ID."""
        self.turns.clear()
        if start_new_session:
            self.session_id = _new_session_id()
            self.created_at = _utc_now_iso()

    def save(self) -> Path:
        """Persist session turns atomically to disk."""
        ensure_data_dirs()
        self.conversations_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "session_id": self.session_id,
            "created_at": self.created_at,
            "updated_at": _utc_now_iso(),
            "turn_count": len(self.turns),
            "turns": [asdict(t) for t in self.turns],
        }
        tmp_path = self.session_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_path.replace(self.session_path)
        return self.session_path

    @classmethod
    def load_session(
        cls,
        path: Path,
        max_window_messages: int = 20,
    ) -> ConversationMemory:
        """Load a persisted session JSON file safely."""
        data = json.loads(path.read_text(encoding="utf-8"))
        turns = [
            ConversationTurn(
                role=str(item.get("role", "user")),
                content=str(item.get("content", "")),
                timestamp=str(item.get("timestamp", "")),
                provider=str(item.get("provider", "")),
                model=str(item.get("model", "")),
                fallback_used=bool(item.get("fallback_used", False)),
            )
            for item in data.get("turns", [])
            if item.get("content")
        ]
        return cls(
            conversations_dir=path.parent,
            max_window_messages=max_window_messages,
            session_id=str(data.get("session_id") or path.stem),
            created_at=str(data.get("created_at") or _utc_now_iso()),
            turns=turns,
        )

    @staticmethod
    def list_sessions(conversations_dir: Path = CONVERSATIONS_DIR) -> list[Path]:
        """Return saved conversation JSON paths sorted newest first."""
        if not conversations_dir.exists():
            return []
        return sorted(
            conversations_dir.glob("session_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
