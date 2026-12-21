"""Gemini adapter and free-tier pacing (design 7.4, 7.12, AD-13).

The rest of the bot sees only `LLM.generate`: contents and the reply are plain JSON
in Gemini's own format (thought signatures included), so a conversation can be
stored and sent back unchanged. Automatic function calling stays off: the bot, not
the SDK, decides what runs.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from src.config import Settings
from src.store import Store

log = logging.getLogger("bot.llm")

PACIFIC = ZoneInfo("America/Los_Angeles")  # requests per day reset at midnight PT
SLOT_WAIT_SECONDS = 40
BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


class QuotaExhausted(Exception):
    """No free-tier request left for this model today."""


class LlmUnavailable(Exception):
    """Server errors or timeouts after retries."""


@dataclass
class Call:
    id: str | None
    name: str
    args: dict[str, Any]


@dataclass
class Reply:
    content: dict[str, Any] | None  # the model turn to append, or None if blocked
    calls: list[Call] = field(default_factory=list)
    text: str = ""
    blocked: bool = False


class LLM(Protocol):
    async def generate(
        self, model: str, system: str, contents: list[dict], tools: list[dict]
    ) -> Reply: ...


def _retry_delay(detail: str) -> int:
    """Seconds from Google's RetryInfo ("retryDelay": "17s"), capped to fit a turn."""
    m = re.search(r"retryDelay'?\"?:\s*'?\"?(\d+)", detail)
    return min(int(m[1]) + 1 if m else 20, 30)


class Gemini:
    def __init__(self, settings: Settings, store: Store):
        from google import genai

        self.settings = settings
        self.store = store
        key = (
            settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key
            else ""
        )
        self.client = genai.Client(api_key=key)

    def _limits(self, model: str) -> tuple[int, int]:
        s = self.settings
        if model == s.llm_fallback_model:
            return s.llm_fallback_rpm, s.llm_fallback_rpd
        return s.llm_rpm, s.llm_rpd

    async def _slot(self, model: str) -> bool:
        """Wait for a free-tier request slot: a token bucket in DynamoDB, shared by
        every Lambda, so requests wait instead of being rejected by Google. The minute
        slot comes first, so a busy minute never uses up a daily one."""
        rpm, rpd = self._limits(model)
        deadline = time.monotonic() + SLOT_WAIT_SECONDS
        while not self.store.take_quota(
            f"{model}#m#{int(time.time() // 60)}", rpm, 180
        ):
            if time.monotonic() > deadline:
                raise LlmUnavailable("busy")  # "try again": keeps history and model
            await asyncio.sleep(60.2 - time.time() % 60)
        day = datetime.now(PACIFIC).date().isoformat()
        return self.store.take_quota(f"{model}#d#{day}", rpd, ttl=2 * 86400)

    async def generate(
        self, model: str, system: str, contents: list[dict], tools: list[dict]
    ) -> Reply:
        from google.genai import errors, types

        if not await self._slot(model):
            raise QuotaExhausted(model)
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t["name"],
                            description=t["description"],
                            parameters_json_schema=t["parameters"],
                        )
                        for t in tools
                    ]
                )
            ]
            if tools
            else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
            # The fallback model refuses MINIMAL (400); LOW is its lowest.
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.MINIMAL
                if model == self.settings.llm_model
                else types.ThinkingLevel.LOW
            ),
        )
        body = [types.Content.model_validate(c) for c in contents]
        for attempt in range(3):
            try:
                r = await asyncio.wait_for(
                    self.client.aio.models.generate_content(
                        model=model, contents=body, config=config
                    ),
                    timeout=self.settings.llm_timeout_seconds,
                )
                break
            except errors.ClientError as e:
                if e.code == 429:
                    # Google counts minutes on a sliding window, our counter on the
                    # clock minute: a per-minute 429 is worth one wait, a per-day
                    # one is not.
                    detail = str(e.details)
                    if attempt == 0 and "PerDay" not in detail:
                        wait = _retry_delay(detail)
                        log.warning(
                            "per-minute 429 on %s; retrying in %ss", model, wait
                        )
                        await asyncio.sleep(wait)
                        continue
                    log.warning("quota rejected by Google for %s", model)
                    raise QuotaExhausted(model) from None
                log.error(
                    "Gemini rejected the request: %s %s %s",
                    e.code,
                    e.status,
                    (e.message or "")[:200],
                )
                raise LlmUnavailable(str(e.code)) from None
            except (errors.ServerError, TimeoutError, OSError) as e:
                if attempt == 2:
                    raise LlmUnavailable(type(e).__name__) from None
                await asyncio.sleep(1 + attempt * 2)
        u = r.usage_metadata
        log.info(
            "llm model=%s in=%s out=%s",
            model,
            getattr(u, "prompt_token_count", None),
            getattr(u, "candidates_token_count", None),
        )
        cand = r.candidates[0] if r.candidates else None
        reason = getattr(getattr(cand, "finish_reason", None), "name", "")
        if cand is None or cand.content is None or not cand.content.parts:
            return Reply(None, blocked=True)
        if reason in BLOCKED:
            return Reply(None, blocked=True)
        calls = [
            Call(
                p.function_call.id,
                p.function_call.name,
                dict(p.function_call.args or {}),
            )
            for p in cand.content.parts
            if p.function_call
        ]
        text = "".join(p.text for p in cand.content.parts if p.text and not p.thought)
        return Reply(
            cand.content.model_dump(mode="json", exclude_none=True), calls, text.strip()
        )
