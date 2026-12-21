"""Agent loop (design 7.4), confirmation gate (7.6) and conversation memory (7.9).

One run per text or photo from an active member. The conversation is stored in
Gemini's own format and only appended to, so thought signatures stay valid. Write
tools never change anything here: their checked calls are held as one pending action,
the member gets a summary written by code with Confirm / Cancel, and only a Confirm
replays exactly those calls.
"""

import asyncio
import base64
import logging
import re
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from src import forms, texts
from src.agent import tools as T
from src.agent.llm import LlmUnavailable, QuotaExhausted, Reply
from src.agent.prompt import SYSTEM_PROMPT
from src.agent.pseudonyms import Names
from src.backend import ApiError, BackendUnavailable, Identity
from src.whatsapp.client import MAX_BUTTONS, TITLE_MAX, Button, Row, WhatsAppError

if TYPE_CHECKING:
    from src.inbound import Deps

log = logging.getLogger("bot.agent")

ACTION_TTL = 600  # a confirmation is valid for 10 minutes (7.6)
MAX_ENTRIES = 40  # then a new conversation starts (7.9)
MAX_DOC = 300_000  # bytes; DynamoDB items stop at 400 KB
PHOTO_PLACEHOLDER = "[The member sent a photo here.]"


class Run:
    """Handles one message for one active member."""

    def __init__(self, deps: "Deps", phone: str, who: Identity):
        self.deps, self.phone, self.who = deps, phone, who
        self.token = who.token
        self.settings = deps.settings

    # --- backend access with the member's token ---------------------------------------

    async def api(self, method: str, path: str, **kw) -> Any:
        try:
            return await self.deps.backend.call(method, path, token=self.token, **kw)
        except ApiError as e:
            if e.status != 401:
                raise
            # The 10-minute token ran out mid-conversation: identify once more (7.12).
            fresh = await self.deps.backend.identify(self.phone)
            if fresh.state != "active" or not fresh.token:
                raise
            self.token = fresh.token
            return await self.deps.backend.call(method, path, token=self.token, **kw)

    def ctx(self) -> T.Ctx:
        return T.Ctx(
            api=self.api,
            who=self.who,
            currency=self.settings.currency,
            send_document=self._send_document,
            send_console_link=self._send_console_link,
            send_form=self._send_form if self.settings.wa_forms else None,
        )

    async def _send_form(self, name: str, data: dict) -> None:
        await forms.send(self.deps.wa, self.phone, name, data)

    async def _send_document(self, data: bytes, filename: str, caption: str) -> None:
        await self.deps.wa.send_document(
            self.phone, data, filename, "text/csv", caption
        )

    async def _send_console_link(self) -> None:
        link = await self.api("POST", "/auth/console-setup/link")
        await self.deps.wa.send_text(
            self.phone,
            texts.CONSOLE_LINK.format(
                minutes=link.get("expires_in_minutes", 30), url=link["url"]
            ),
        )

    # --- conversation -------------------------------------------------------------------

    def load(self) -> dict | None:
        doc = self.deps.store.conversation(self.phone)
        if not doc:
            return None
        idle = (
            time.time() - doc.get("last", 0) > self.settings.session_idle_minutes * 60
        )
        if idle or len(doc["contents"]) >= MAX_ENTRIES:
            return None
        return doc

    async def context_text(self, names: Names) -> str:
        """Per-conversation facts, sent as the first part of the first user turn so
        the system instruction is the same for everyone (7.4)."""
        tz = ZoneInfo(self.settings.household_timezone)
        today = datetime.now(tz).strftime("%A %Y-%m-%d")
        me = names.remember(self.who.user_id or 0, self.who.fname or "")
        try:
            carts = await self.ctx().carts()
        except (ApiError, BackendUnavailable):
            carts = []
        open_cart = (
            "Open carts: "
            + "; ".join(
                f"{c.get('title') or 'untitled'} of "
                f"{names.remember(c['owner']['id'], c['owner']['name'])}"
                f"{' (yours)' if c['owner']['id'] == self.who.user_id else ''}"
                f" (cart_id {c['id']})"
                for c in carts
            )
            + "."
            if carts
            else "No cart is open."
        )
        return (
            f"[Context from the app, not from the member] You are talking to you "
            f"({me}), role {self.who.role}. Today is {today} "
            f"({self.settings.household_timezone}). {open_cart}"
        )

    def save(self, doc: dict) -> None:
        for c in doc["contents"]:  # photos are kept only for the run that used them
            c["parts"] = [
                {"text": PHOTO_PLACEHOLDER} if "inline_data" in p else p
                for p in c.get("parts", [])
            ]
        doc["last"] = int(time.time())
        if len(str(doc)) > MAX_DOC:
            self.deps.store.delete_conversation(self.phone)
            return
        self.deps.store.save_conversation(self.phone, doc)

    @staticmethod
    def append(doc: dict, role: str, parts: list[dict]) -> None:
        """Keep turns alternating: a user turn right after a user turn (an unanswered
        confirmation, say) first gets a short model turn."""
        last = doc["contents"][-1]["role"] if doc["contents"] else None
        if role == "user" and last == "user":
            doc["contents"].append(
                {"role": "model", "parts": [{"text": "(Nothing was changed.)"}]}
            )
        doc["contents"].append({"role": role, "parts": parts})

    # --- entry points ---------------------------------------------------------------------

    async def message(self, text: str, photo: tuple[bytes, str] | None = None) -> None:
        waiting = self.deps.store.action(self.phone)
        word = text.strip().lower().rstrip("!. ")
        if waiting and not photo and word in texts.YES_WORDS:
            await self.decide(waiting["id"], confirm=True)
            return
        if waiting and not photo and word in texts.NO_NO_WORDS:
            await self.decide(waiting["id"], confirm=False)
            return
        if waiting:  # any other message cancels it and is handled as new (FR-BOT-4)
            self.deps.store.decide_action(self.phone, waiting["id"], "cancelled")
        if not photo and word in texts.START_OVER_WORDS:
            self.deps.store.delete_conversation(self.phone)
            await self.deps.wa.send_text(self.phone, texts.STARTED_OVER)
            return

        doc = self.load()
        names = Names(doc["names"] if doc else None)
        parts: list[dict] = []
        if doc is None:
            doc = {
                "model": self.settings.llm_model,
                "contents": [],
                "started": int(time.time()),
            }
            parts.append({"text": await self.context_text(names)})
        if photo:
            data, mime = photo
            parts.append(
                {
                    "inline_data": {
                        "mime_type": mime,
                        "data": base64.b64encode(data).decode(),
                    }
                }
            )
        if text.strip():
            parts.append({"text": text.strip()[:4000]})
        self.user_parts = [
            p for p in parts if not p.get("text", "").startswith("[Context")
        ]
        self.append(doc, "user", parts)
        try:
            await self.loop(doc, names)
        finally:
            doc["names"] = names.known
            last = doc["contents"][-1] if doc["contents"] else {}
            if any("function_call" in p for p in last.get("parts", [])):
                doc["contents"].pop()  # never save a call without its response
            self.save(doc)

    async def loop(self, doc: dict, names: Names) -> None:
        wa, llm, s = self.deps.wa, self.deps.llm, self.settings
        if llm is None:
            await wa.send_text(self.phone, texts.LLM_DOWN)
            return
        declarations = [
            t.declaration()
            for t in T.available(self.who)
            if t.name != "open_form" or s.wa_forms
        ]
        ctx = self.ctx()
        ctx.names = names
        for _ in range(s.llm_max_calls):
            try:
                reply: Reply = await llm.generate(
                    doc["model"], SYSTEM_PROMPT, doc["contents"], declarations
                )
            except QuotaExhausted:
                if doc["model"] == s.llm_fallback_model:
                    log.warning("free tier exhausted on both models")
                    await wa.send_text(self.phone, texts.QUOTA_OUT)
                    return
                # A conversation stays on its model (thought signatures), so the
                # fallback starts over with just this message.
                log.warning("quota exhausted on %s; using the fallback", doc["model"])
                doc["model"] = s.llm_fallback_model
                doc["contents"] = [
                    {
                        "role": "user",
                        "parts": [
                            {"text": await self.context_text(names)},
                            *self.user_parts,
                        ],
                    }
                ]
                continue
            except LlmUnavailable:
                await wa.send_text(self.phone, texts.LLM_DOWN)
                return
            if reply.blocked or reply.content is None:
                await wa.send_text(self.phone, texts.BLOCKED)
                return
            doc["contents"].append(reply.content)
            if not reply.calls:
                text = whatsapp_format(names.restore(reply.text))
                await wa.send_text(self.phone, text or texts.STUCK)
                return

            responses, planned, skipped, choose = await self.run_calls(
                ctx, names, reply
            )
            doc["contents"].append({"role": "user", "parts": responses})
            if planned:
                await self.hold(planned, [names.restore(x) for x in skipped])
                return
            if choose:
                await self.choose(doc, names, choose)
                return
        await wa.send_text(self.phone, texts.STUCK)

    async def run_calls(
        self, ctx: T.Ctx, names: Names, reply: Reply
    ) -> tuple[list[dict], list[T.Planned], list[str], dict | None]:
        planned: list[T.Planned] = []
        skipped: list[str] = []  # writes that failed their checks (FR-BOT-18)
        choose: dict | None = None

        async def one(call) -> dict:
            nonlocal choose
            tool = T.TOOLS.get(call.name)
            if tool is None or not tool.allowed(self.who):
                return {"error": "That tool isn't available."}
            try:
                if tool.kind == "ui":
                    choose = call.args
                    return {"status": "shown_to_user; wait for their pick"}
                result = await tool.fn(ctx, call.args)
                if tool.kind == "write":
                    planned.append(result)
                    return {"status": "awaiting_confirmation"}
                return names.scrub(result)
            except T.ToolError as e:
                if tool.kind == "write":
                    skipped.append(str(e))
                return {"error": str(e)}
            except ApiError as e:
                return {"error": T.explain(e, ctx.person)}
            except BackendUnavailable:
                if tool.kind == "write":  # listed as not added in the summary
                    skipped.append(texts.ERRORS["server"])
                return {"error": texts.ERRORS["server"]}
            except (TypeError, ValueError, KeyError):
                log.exception("tool %s failed on its arguments", call.name)
                return {"error": "Those details didn't work. Please check them."}

        # Read tools run in parallel; writes are only checks, so they can too.
        results = await asyncio.gather(*(one(c) for c in reply.calls))
        responses = [
            {
                "function_response": {
                    **({"id": c.id} if c.id else {}),
                    "name": c.name,
                    "response": r,
                }
            }
            for c, r in zip(reply.calls, results, strict=True)
        ]
        return responses, planned, skipped, choose

    # --- the gate -----------------------------------------------------------------------

    async def hold(self, planned: list[T.Planned], skipped: list[str] = ()) -> None:
        action = {
            "id": uuid.uuid4().hex[:12],
            "calls": [asdict(p) for p in planned],
            "expires_at": int(time.time()) + ACTION_TTL,
        }
        self.deps.store.save_action(self.phone, action)
        if len(planned) == 1 and not skipped:
            body = texts.CONFIRM_ASK.format(summary=planned[0].summary + ".")
        else:
            lines = _grouped(planned)
            if skipped:
                not_added = "\n".join(f"- {x}" for x in skipped)
                lines += "\n\n" + texts.NOT_ADDED.format(lines=not_added)
            body = texts.CONFIRM_MANY.format(lines=lines)
        try:
            await self.deps.wa.send_buttons(
                self.phone,
                body,
                [
                    Button(f"confirm:{action['id']}", texts.BTN_CONFIRM),
                    Button(f"cancel:{action['id']}", texts.BTN_CANCEL),
                ],
            )
        except WhatsAppError:  # never confirmable without the summary being seen
            self.deps.store.decide_action(self.phone, action["id"], "cancelled")
            raise

    async def decide(self, action_id: str, confirm: bool) -> None:
        """A Confirm / Cancel tap or a yes / no word. The conditional update makes a
        double tap run once (7.6)."""
        act = self.deps.store.decide_action(
            self.phone, action_id, "confirmed" if confirm else "cancelled"
        )
        if act is None:
            await self.deps.wa.send_text(self.phone, texts.EXPIRED)
            return
        if not confirm:
            await self._report(texts.CANCELLED)
            return
        await self._report(await self._execute(act["calls"]))

    async def form(self, raw: str) -> None:
        """A submitted form (src/forms.py). Tapping its submit button was the
        confirmation, so the tool's checked call runs at once."""
        name, answers = forms.parse(raw)
        tool = T.TOOLS.get(name)
        if name not in T.FORMS or tool is None or not tool.allowed(self.who):
            await self.deps.wa.send_text(self.phone, texts.NO_PERMISSION)
            return
        if waiting := self.deps.store.action(self.phone):  # as any new message does
            self.deps.store.decide_action(self.phone, waiting["id"], "cancelled")
        ctx = self.ctx()
        try:
            planned = await tool.fn(ctx, answers)
        except (T.ToolError, ApiError, TypeError, ValueError, KeyError) as e:
            problem = (
                T.explain(e)
                if isinstance(e, ApiError)
                else str(e)
                if isinstance(e, T.ToolError)
                else "some details didn't work."
            )
            await self._report(texts.FORM_PROBLEM.format(problem=problem))
            try:
                await forms.send(
                    self.deps.wa, self.phone, name, await T.form_data(ctx, name)
                )
            except (T.ToolError, ApiError):
                pass
            return
        await self._report(await self._execute([asdict(planned)]))

    async def _execute(self, calls: list[dict]) -> str:
        """Run checked calls in order; the result in plain words."""
        done, failed = [], []
        for call in calls:
            try:
                await self.api(call["method"], call["path"], json=call["body"])
                done.append(call["done"])
            except ApiError as e:
                failed.append(f"{call['summary']} — {T.explain(e)}")
            except BackendUnavailable:
                failed.append(f"{call['summary']} — {texts.ERRORS['server']}")
        if not failed:
            return texts.DONE.format(lines=".\n".join(done))
        if done:
            return texts.PARTLY_DONE.format(
                done="; ".join(done), failed="\n".join(failed)
            )
        return texts.NOT_DONE.format(failed="\n".join(failed))

    async def _report(self, msg: str) -> None:
        """Send the result and record it as a model turn, so the next message knows
        what happened."""
        await self.deps.wa.send_text(self.phone, msg)
        doc = self.load()
        if doc is not None:
            self.append(doc, "model", [{"text": msg}])
            self.save(doc)

    async def choose(self, doc: dict, names: Names, args: dict) -> None:
        options = [o for o in (args.get("options") or []) if o.get("title")][:10]
        question = whatsapp_format(names.restore(str(args.get("question") or "")))
        if not options:
            await self.deps.wa.send_text(self.phone, question or texts.STUCK)
            return
        doc["options"] = [names.restore(str(o["title"])) for o in options]
        titles = doc["options"]
        if len(options) <= MAX_BUTTONS and all(len(t) <= TITLE_MAX for t in titles):
            await self.deps.wa.send_buttons(
                self.phone,
                question or "Which one?",
                [Button(f"pick:{i}", t) for i, t in enumerate(titles)],
            )
        else:
            await self.deps.wa.send_list(
                self.phone,
                question or "Which one?",
                texts.CHOOSE_BUTTON,
                [
                    Row(f"pick:{i}", t, names.restore(str(o.get("description") or "")))
                    for i, (t, o) in enumerate(zip(titles, options, strict=True))
                ],
            )

    def picked(self, index: int) -> str | None:
        doc = self.deps.store.conversation(self.phone) or {}
        options = doc.get("options") or []
        return options[index] if 0 <= index < len(options) else None


def whatsapp_format(text: str) -> str:
    """Markdown bold to WhatsApp bold; headings to plain lines."""
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    return re.sub(r"(?m)^#{1,6}\s*", "", text).strip()


def _grouped(planned: list[T.Planned]) -> str:
    """One line per change; changes to a cart under its name (design 6.2)."""
    out: list[str] = []
    groups: dict[str | None, list[T.Planned]] = {}
    for p in planned:
        groups.setdefault(p.group, []).append(p)
    if len(groups) == 1 and None in groups:
        return "\n".join(f"- {p.summary}" for p in planned)
    for group, items in groups.items():
        if group is None:
            out += [f"- {p.summary}" for p in items]
        else:
            out.append(group)
            out += [f"  - {p.line or p.summary}" for p in items]
    return "\n".join(out)
