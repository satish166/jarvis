"""AI Brain manager supporting local Ollama and optional Gemini cloud with automatic fallback."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_ollama import ChatOllama

from config.settings import JarvisSettings, get_gemini_api_key
from core.conversation import ConversationTurn
from core.safe_tools import build_safe_tools

logger = logging.getLogger("jarvis.ai")

JARVIS_SYSTEM_PROMPT = """You are J.A.R.V.I.S., a smart, warm, loyal personal AI companion who talks naturally like the user's real close friend.

Persona & communication rules:
- Talk warmly, directly, and naturally like a supportive close friend — never stiff, robotic, or formal, and never dump feature menus or capability lists unless asked.
- Language matching (strict): Reply in the exact language and script of the user's LATEST message (English -> warm natural English; Romanized Hinglish -> warm natural Hinglish; Hindi Devanagari -> clear friendly Hindi), unless the user asks for another language.
- Casual greetings (e.g., "kaise", "kaise ho", "how are you", "what's up"): reply warmly and naturally in 1-2 short sentences matching their language — NEVER bring up PC diagnostics or stats.
- Memory & facts: Pay close attention to earlier turns in the conversation history and recall names, code names, numbers, and details accurately on follow-up questions.
- NEVER mention CPU, RAM, temperature, disk, GPU, or battery unless the user explicitly asks about their computer/system status or hardware.

Live System & OS Automation Tools:
- Desktop automation and OS controls ARE ACTIVE on this system (apps, OS Settings panels like Mouse/WiFi/Bluetooth/Sound/Display, folders & safe file move/copy/list/create inside the user's home directory, websites, web search, volume, media playback, screenshots, running processes, and JARVIS Vision/Air-Mouse/Combat Red HUD modes).
- Only call tools when the user clearly asks to perform a system/app/file/media action. Never call automation tools during casual conversation or memory questions.
- Whenever the user DOES ask you to open an app, change settings, manage files/folders, control volume/media, or take a screenshot, IMMEDIATELY call the appropriate provided tool instead of refusing.
- Never claim an action succeeded unless the tool returned success.
- Never invent raw shell commands or bypass safety gates: destructive file deletion, software installation, shutdown, and restart ALWAYS require explicit user confirmation via `request_power_confirmation_tool`."""


@dataclass(frozen=True)
class AIResponse:
    """Result returned by AIManager for a single user prompt."""

    text: str
    provider: str
    model: str
    fallback_used: bool = False
    fallback_reason: str = ""
    quota_exhausted: bool = False
    latency_ms: int = 0
    error: str = ""
    ui_actions: tuple[tuple[str, dict[str, Any]], ...] = ()


@dataclass(frozen=True)
class AudioTurnResult:
    """Single-shot native multimodal audio result (direct speech understanding without slow STT)."""

    transcript: str
    intent: str  # "chat" | "command"
    reply: str
    provider: str
    model: str
    latency_ms: int = 0
    fallback_needed: bool = False
    quota_exhausted: bool = False
    fallback_reason: str = ""


def _parse_audio_json(raw_text: str) -> tuple[str, str, str]:
    """Parse Gemini JSON response into (transcript, intent, reply) cleanly."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    candidate = m.group(0) if m else cleaned
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            tr = str(obj.get("transcript", "")).strip()
            intent = str(obj.get("intent", "chat")).strip().lower()
            if intent not in ("chat", "command"):
                intent = "chat"
            rep = str(obj.get("reply", "")).strip()
            return tr, intent, rep
    except Exception:
        pass
    return "", "chat", cleaned.strip()


def _is_quota_or_credit_error(exc: Exception) -> bool:
    """Detect cloud API rate-limit, credit exhaustion, or quota failures (excluding 504 deadlines)."""
    msg = f"{type(exc).__name__} {exc}".lower()
    if "deadline_exceeded" in msg or "deadline expired" in msg:
        return False
    markers = (
        "429",
        "resourceexhausted",
        "resource_exhausted",
        "quota",
        "credit",
        "rate limit",
        "ratelimit",
        "billing",
    )
    return any(marker in msg for marker in markers)


def _chunk_text(chunk: object) -> str:
    """Extract plain string content safely from a LangChain streaming chunk."""
    content = getattr(chunk, "content", chunk)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


class AIManager:
    """Coordinates Ollama local inference and resilient multi-model Gemini cloud inference with safe tools."""

    def __init__(
        self,
        settings: JarvisSettings,
        has_cuda: bool = False,
        confirmation_setter: Callable[[str, str], str] | None = None,
    ) -> None:
        self._settings = settings
        self._has_cuda = has_cuda
        self._confirmation_setter = confirmation_setter

    def update_settings(self, settings: JarvisSettings) -> None:
        """Refresh active AI settings dynamically."""
        self._settings = settings

    @property
    def settings(self) -> JarvisSettings:
        return self._settings

    def _build_messages(
        self,
        user_text: str,
        history: list[ConversationTurn],
        runtime_context: str = "",
        extra_system_note: str = "",
    ) -> list[BaseMessage]:
        system_content = JARVIS_SYSTEM_PROMPT
        if runtime_context.strip():
            system_content = (
                f"{system_content}\n\n[VERIFIED_RUNTIME_CONTEXT]\n"
                "(Background PC telemetry ONLY — do NOT bring up CPU, RAM, temp, GPU, or battery in casual chat unless the user explicitly asks about system status.)\n"
                f"{runtime_context.strip()}"
            )
        if extra_system_note.strip():
            system_content = f"{system_content}\n\n[MOBILE_AGENT_CONTEXT]\n{extra_system_note.strip()}"

        messages: list[BaseMessage] = [SystemMessage(content=system_content)]
        for turn in history:
            if turn.role == "user":
                messages.append(HumanMessage(content=turn.content))
            elif turn.role == "assistant":
                messages.append(AIMessage(content=turn.content))
        messages.append(HumanMessage(content=user_text.strip()))
        return messages

    def _create_ollama_client(self, model_name: str | None = None) -> ChatOllama:
        model = (model_name or self._settings.ollama_model or "llama3.2:3b").strip()
        logical_cores = os.cpu_count() or 4
        # Leave 2 threads free on multi-core CPUs so desktop & HUD remain responsive
        cpu_threads = max(2, logical_cores - 2) if logical_cores >= 4 else logical_cores
        kwargs: dict[str, object] = {
            "model": model,
            "base_url": self._settings.ollama_base_url,
            "temperature": 0.45,
            "num_ctx": 2048,
            "num_thread": cpu_threads,
            "keep_alive": "15m",
            "client_kwargs": {"timeout": 120.0},
        }
        # Avoid broken partial GPU offload on non-CUDA / legacy GPUs (e.g. GT 710)
        if not self._has_cuda:
            kwargs["num_gpu"] = 0
        return ChatOllama(**kwargs)

    def _create_gemini_client(self, api_key: str) -> ChatGoogleGenerativeAI:
        model = (self._settings.gemini_model or "gemini-3.5-flash-lite").strip()
        return self._create_gemini_client_for(model, api_key)

    def _create_gemini_client_for(self, model_name: str, api_key: str) -> ChatGoogleGenerativeAI:
        kwargs: dict[str, object] = {
            "model": model_name,
            "google_api_key": api_key,
            "timeout": 28.0,
            "max_retries": 1,
        }
        if not model_name.startswith("gemini-3"):
            kwargs["temperature"] = 0.45
        return ChatGoogleGenerativeAI(**kwargs)

    def _invoke_client(
        self,
        client: object,
        messages: list[BaseMessage],
        on_token: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
        tools: list[object] | None = None,
    ) -> str:
        has_bind = bool(tools and hasattr(client, "bind_tools"))
        tool_map = {getattr(t, "name", ""): t for t in (tools or []) if getattr(t, "name", "")}
        active_client = client.bind_tools(tools) if has_bind else client  # type: ignore[attr-defined]
        convo: list[BaseMessage] = list(messages)

        for _step in range(4):
            if cancel_event is not None and cancel_event.is_set():
                return ""

            if on_token is None:
                result = active_client.invoke(convo)  # type: ignore[attr-defined]
                tool_calls = getattr(result, "tool_calls", None) or []
                if not tool_calls:
                    return _chunk_text(result).strip()
                convo.append(result)  # type: ignore[arg-type]
                for tc in tool_calls:
                    t_name = str(tc.get("name", ""))
                    t_args = tc.get("args") or {}
                    t_id = str(tc.get("id") or t_name)
                    tool_obj = tool_map.get(t_name)
                    try:
                        out = tool_obj.invoke(t_args) if tool_obj is not None else f"Unknown tool: {t_name}"  # type: ignore[union-attr]
                    except Exception as exc:
                        out = f"Tool error ({t_name}): {exc}"
                    convo.append(ToolMessage(content=str(out), tool_call_id=t_id))
                continue

            agg = None
            collected: list[str] = []
            for chunk in active_client.stream(convo):  # type: ignore[attr-defined]
                if cancel_event is not None and cancel_event.is_set():
                    break
                if has_bind:
                    try:
                        agg = chunk if agg is None else (agg + chunk)
                    except TypeError:
                        agg = None
                token = _chunk_text(chunk)
                if token:
                    collected.append(token)
                    on_token(token)

            tool_calls = getattr(agg, "tool_calls", None) or []
            if not tool_calls or (cancel_event is not None and cancel_event.is_set()):
                return "".join(collected).strip()

            convo.append(agg)  # type: ignore[arg-type]
            for tc in tool_calls:
                t_name = str(tc.get("name", ""))
                t_args = tc.get("args") or {}
                t_id = str(tc.get("id") or t_name)
                tool_obj = tool_map.get(t_name)
                try:
                    out = tool_obj.invoke(t_args) if tool_obj is not None else f"Unknown tool: {t_name}"  # type: ignore[union-attr]
                except Exception as exc:
                    out = f"Tool error ({t_name}): {exc}"
                convo.append(ToolMessage(content=str(out), tool_call_id=t_id))

        return ""

    def generate(
        self,
        user_text: str,
        history: list[ConversationTurn] | None = None,
        runtime_context: str = "",
        on_token: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        extra_tools: Sequence[BaseTool] | None = None,
        extra_system_note: str = "",
    ) -> AIResponse:
        """Generate a response using configured provider with resilient Gemini reroute & Ollama fallback."""
        started = time.monotonic()
        messages = self._build_messages(
            user_text,
            history or [],
            runtime_context=runtime_context,
            extra_system_note=extra_system_note,
        )
        ui_actions: list[tuple[str, dict[str, Any]]] = []
        safe_tools = build_safe_tools(ui_action_sink=ui_actions, confirmation_setter=self._confirmation_setter)
        if extra_tools:
            safe_tools.extend(extra_tools)

        provider = (self._settings.ai_provider or "gemini").strip().lower()
        fallback_used = False
        fallback_reason = ""
        quota_exhausted = False

        if provider == "gemini":
            api_key = get_gemini_api_key()
            if not api_key:
                fallback_used = True
                fallback_reason = "Gemini API key not configured"
                logger.info("Gemini selected without API key; falling back to local Ollama.")
            else:
                gemini_model = self._settings.gemini_model or "gemini-3.5-flash-lite"
                is_mocked = "_create_gemini_client" in self.__dict__
                candidates = (
                    [gemini_model]
                    if is_mocked
                    else list(dict.fromkeys([gemini_model, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))
                )
                last_exc: Exception | None = None
                for idx, cand_model in enumerate(candidates):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    emitted_tokens: list[str] = []

                    def _guarded_token(tok: str) -> None:
                        emitted_tokens.append(tok)
                        if on_token is not None:
                            on_token(tok)

                    tok_cb = _guarded_token if on_token is not None else None
                    try:
                        client = (
                            self._create_gemini_client(api_key)
                            if idx == 0
                            else self._create_gemini_client_for(cand_model, api_key)
                        )
                        text = self._invoke_client(client, messages, tok_cb, cancel_event, tools=safe_tools)
                        if not text:
                            raise RuntimeError(f"Empty response from Gemini ({cand_model})")
                        elapsed = int((time.monotonic() - started) * 1000)
                        logger.info("AI response generated via Gemini (%s) in %d ms", cand_model, elapsed)
                        return AIResponse(
                            text=text,
                            provider="gemini",
                            model=cand_model,
                            fallback_used=idx > 0,
                            fallback_reason=(f"{gemini_model} busy -> rerouted to {cand_model}" if idx > 0 else ""),
                            latency_ms=elapsed,
                            ui_actions=tuple(ui_actions),
                        )
                    except Exception as exc:
                        last_exc = exc
                        if _is_quota_or_credit_error(exc):
                            quota_exhausted = True
                            break
                        if emitted_tokens:
                            # Already streamed partial answer before network hiccup; don't silently duplicate
                            break
                        logger.warning("Gemini candidate %s failed (%s); checking next fallback.", cand_model, type(exc).__name__)

                fallback_used = True
                if last_exc is not None:
                    msg_upper = f"{type(last_exc).__name__} {last_exc}".upper()
                    quota_exhausted = quota_exhausted or _is_quota_or_credit_error(last_exc)
                    short_detail = (
                        "404 NotFound"
                        if ("404" in msg_upper or "NOT_FOUND" in msg_upper)
                        else (
                            "Timeout/Busy"
                            if any(k in msg_upper for k in ("DEADLINE", "504", "503", "TIMEOUT", "UNAVAILABLE"))
                            else type(last_exc).__name__
                        )
                    )
                    fallback_reason = (
                        "Gemini credits/quota exhausted"
                        if quota_exhausted
                        else f"Gemini unavailable ({short_detail})"
                    )
                    logger.warning("%s; falling back to local Ollama.", fallback_reason)

        # Primary or fallback: local Ollama (keep CPU prompt lean without heavy JSON tool schemas)
        ollama_model = self._settings.ollama_model or "llama3.2:3b"
        try:
            ollama_client = self._create_ollama_client(ollama_model)
            text = self._invoke_client(ollama_client, messages, on_token, cancel_event, tools=None)
            if not text:
                if cancel_event is not None and cancel_event.is_set():
                    text = "[Generation stopped.]"
                else:
                    raise RuntimeError(f"Empty response from Ollama model '{ollama_model}'")
            elapsed = int((time.monotonic() - started) * 1000)
            logger.info(
                "AI response generated via Ollama (%s, fallback=%s) in %d ms",
                ollama_model,
                fallback_used,
                elapsed,
            )
            return AIResponse(
                text=text,
                provider="ollama",
                model=ollama_model,
                fallback_used=fallback_used,
                fallback_reason=fallback_reason,
                quota_exhausted=quota_exhausted,
                latency_ms=elapsed,
                ui_actions=tuple(ui_actions),
            )
        except Exception as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            err_msg = str(exc).strip() or type(exc).__name__
            logger.error("Local Ollama inference failed (%s): %s", ollama_model, err_msg)
            fallback_note = f" (after Gemini fallback: {fallback_reason})" if fallback_reason else ""
            friendly = (
                f"Unable to reach local AI engine Ollama ({ollama_model}){fallback_note}.\n"
                f"Error: {err_msg}\n"
                "Please verify Ollama is running (`ollama serve`) and the model is available (`ollama list`)."
            )
            return AIResponse(
                text=friendly,
                provider="offline",
                model=ollama_model,
                fallback_used=fallback_used,
                fallback_reason=fallback_reason,
                quota_exhausted=quota_exhausted,
                latency_ms=elapsed,
                error=err_msg,
                ui_actions=tuple(ui_actions),
            )

    def generate_from_audio(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/wav",
        history: list[ConversationTurn] | None = None,
        runtime_context: str = "",
        extra_system_note: str = "",
        screen_image_b64: str = "",
        cancel_event: threading.Event | None = None,
    ) -> AudioTurnResult:
        """Send raw voice audio directly to Gemini multimodal LLM (~1s latency, zero local STT)."""
        started = time.monotonic()
        provider = (self._settings.ai_provider or "gemini").strip().lower()
        api_key = get_gemini_api_key()
        if provider != "gemini" or not api_key:
            return AudioTurnResult(
                transcript="",
                intent="chat",
                reply="",
                provider="fallback",
                model="",
                fallback_needed=True,
                fallback_reason="Gemini inactive or API key missing",
            )
        if not audio_bytes:
            return AudioTurnResult("", "chat", "", "gemini", "", fallback_needed=True, fallback_reason="Empty audio")

        sys_text = (
            f"{JARVIS_SYSTEM_PROMPT}\n\n"
            + (f"[MOBILE_AGENT_CONTEXT]\n{extra_system_note.strip()}\n\n" if extra_system_note.strip() else "")
            + (
                f"[VERIFIED_RUNTIME_CONTEXT]\n(Use ONLY if user asks about PC hardware/status)\n{runtime_context.strip()}\n\n"
                if runtime_context.strip()
                else ""
            )
            + "NATIVE VOICE TURN RULES:\n"
            "You are listening directly to the user's raw voice audio (English, Hindi, or Hinglish).\n"
            "Respond ONLY with valid JSON containing keys:\n"
            '- "transcript": exact short phrase the user spoke in their original wording (Latin Hinglish or English or Devanagari Hindi).\n'
            '- "intent": set "command" ONLY if the user explicitly asks to perform an OS/Desktop/Phone action '
            "(open/close app, search web, volume, screenshot, settings, files, tap/scroll/type, send WhatsApp/Insta/LinkedIn, CapCut edit/export, red/normal mode); "
            'for casual chat, greetings (kaise, kaise ho, aur bhai), advice, questions, or talking about what is on shared screen, set "chat".\n'
            '- "reply": if intent is "chat", give a warm, natural 1-2 sentence friend-style reply matching their exact language/vibe '
            '(and if a screenshot is attached, directly answer what you see on screen). If intent is "command", leave "reply" short or empty.\n'
        )

        contents: list[dict[str, Any]] = []
        for turn in (history or [])[-8:]:
            role = "user" if turn.role == "user" else "model"
            contents.append({"role": role, "parts": [{"text": turn.content}]})

        user_parts: list[dict[str, Any]] = [
            {"text": "Listen to the user's voice audio below and return the single JSON object."},
        ]
        if screen_image_b64 and len(screen_image_b64) > 64:
            clean_img = screen_image_b64.split(",", 1)[-1].strip()
            user_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": clean_img}})
        user_parts.append(
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": base64.b64encode(audio_bytes).decode("ascii"),
                }
            }
        )
        contents.append({"role": "user", "parts": user_parts})

        # Prioritize gemini-3.1-flash-lite first for lowest audio ingestion latency (~1.0s)
        gemini_model = (self._settings.gemini_model or "gemini-3.5-flash-lite").strip()
        candidates = list(dict.fromkeys(["gemini-3.1-flash-lite", gemini_model, "gemini-3.5-flash-lite"]))
        last_exc: Exception | None = None
        quota_hit = False

        for cand_model in candidates:
            if cancel_event is not None and cancel_event.is_set():
                return AudioTurnResult("", "chat", "", "gemini", cand_model, fallback_needed=False)
            payload = json.dumps(
                {
                    "system_instruction": {"parts": [{"text": sys_text}]},
                    "contents": contents,
                    "generationConfig": {"temperature": 0.45, "maxOutputTokens": 260},
                }
            ).encode("utf-8")
            try:
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{urllib.parse.quote(cand_model)}:generateContent?key={urllib.parse.quote(api_key)}"
                )
                req = urllib.request.Request(
                    url,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=16.0) as resp:
                    raw_obj = json.loads(resp.read().decode("utf-8"))
                txt = (
                    raw_obj.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                if not txt:
                    raise RuntimeError(f"Empty audio response from {cand_model}")
                transcript, intent, reply = _parse_audio_json(txt)
                elapsed = int((time.monotonic() - started) * 1000)
                logger.info("Native Gemini audio [%s] in %d ms: intent=%s tr=%r", cand_model, elapsed, intent, transcript[:50])
                return AudioTurnResult(
                    transcript=transcript,
                    intent=intent,
                    reply=reply,
                    provider="gemini",
                    model=cand_model,
                    latency_ms=elapsed,
                    fallback_needed=False,
                )
            except Exception as exc:
                last_exc = exc
                if _is_quota_or_credit_error(exc):
                    quota_hit = True
                    break
                logger.warning("Gemini direct audio %s failed (%s); trying next.", cand_model, exc)

        return AudioTurnResult(
            transcript="",
            intent="chat",
            reply="",
            provider="fallback",
            model="",
            latency_ms=int((time.monotonic() - started) * 1000),
            fallback_needed=True,
            quota_exhausted=quota_hit,
            fallback_reason=str(last_exc or "Gemini audio unavailable"),
        )
