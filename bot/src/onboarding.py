"""Sign-up state machine for unknown numbers (design 7.3). Plain code, no LLM.

(first message) -> NAME -> [LNAME] -> CONFIRM -> POST /internal/join
"""

import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src import texts
from src.backend import ApiError, Backend
from src.models import Onboarding
from src.whatsapp.client import TITLE_MAX, Button, WhatsApp
from src.whatsapp.webhook import BUTTON, TEXT

NAME, LNAME, CONFIRM = "name", "lname", "confirm"
IDLE = timedelta(hours=24)
PART_MAX = 50  # backend JoinIn: fname/lname 1..50

P_PROFILE, P_TYPE, P_JOIN, P_RENAME = (
    "onboard:profile",
    "onboard:type",
    "onboard:join",
    "onboard:rename",
)

_PREFIX = re.compile(
    r"^(?:hi|hello|hey)?[\s,!.]*(?:my name is|my name's|i am|i'm|im|it's|this is)\s+",
    re.IGNORECASE,
)
# Letters (any script) with inner apostrophes, hyphens and dots: "O'Neil", "Jean-Luc".
_PART = re.compile(r"[^\W\d_](?:[^\W\d_]|['’.-](?=[^\W\d_]))*\.?")  # noqa: RUF001 - curly apostrophe is intended


def parse_name(text: str) -> tuple[str, str | None] | None:
    """("First", "Last") or ("First", None) for one word; None if it isn't a name."""
    text = _PREFIX.sub("", text.strip()).strip(" .!")
    parts = text.split()
    if not parts or len(parts) > 6 or not all(_PART.fullmatch(p) for p in parts):
        return None
    if text.islower():  # "priya shah" -> "Priya Shah"; "van der Berg" stays
        parts = [p[0].upper() + p[1:] for p in parts]
    fname, lname = parts[0], " ".join(parts[1:]) or None
    if len(fname) > PART_MAX or (lname and len(lname) > PART_MAX):
        return None
    return fname, lname


def parse_last_name(text: str) -> str | None:
    """A last name may have several words ("van der Berg")."""
    parsed = parse_name(text)
    if parsed is None:
        return None
    full = " ".join(p for p in parsed if p)
    return full if len(full) <= PART_MAX else None


async def handle(
    db: AsyncSession,
    wa: WhatsApp,
    backend: Backend,
    phone: str,
    kind: str,
    value: str,
    profile_name: str | None,
) -> None:
    row = await db.get(Onboarding, phone, with_for_update=True)
    if row is not None and row.updated_at < await db.scalar(select(func.now())) - IDLE:
        await db.delete(row)  # idle for a day: start again
        await db.flush()
        row = None
    if row is None:
        await _greet(db, wa, phone, profile_name)
        return

    row.updated_at = func.now()
    if kind not in (TEXT, BUTTON):
        await wa.send_text(phone, texts.TYPE_PLEASE)
        await _prompt(wa, row)
        return

    if row.step == NAME:
        await _on_name(wa, row, kind, value)
    elif row.step == LNAME:
        await _on_last_name(wa, row, kind, value)
    else:
        await _on_confirm(db, wa, backend, row, kind, value)


async def _greet(db: AsyncSession, wa: WhatsApp, phone: str, profile_name: str | None):
    parsed = parse_name(profile_name) if profile_name else None
    usable = " ".join(parsed) if parsed and parsed[1] else None
    db.add(Onboarding(phone=phone, step=NAME, profile_name=usable))
    await db.flush()
    if usable:
        title = texts.BTN_USE_PROFILE.format(name=usable)
        if len(title) > TITLE_MAX:
            title = texts.BTN_USE_PROFILE_SHORT
        await wa.send_buttons(
            phone,
            texts.GREET + texts.GREET_WITH_PROFILE.format(name=usable),
            [Button(P_PROFILE, title), Button(P_TYPE, texts.BTN_TYPE_NAME)],
        )
    else:
        await wa.send_text(phone, texts.GREET + texts.GREET_TYPE_NAME)


async def _prompt(wa: WhatsApp, row: Onboarding) -> None:
    """Ask again for whatever the current step needs."""
    if row.step == NAME:
        await wa.send_text(row.phone, texts.ASK_NAME)
    elif row.step == LNAME:
        await wa.send_text(row.phone, texts.ASK_LAST_NAME.format(fname=row.fname))
    else:
        await wa.send_buttons(
            row.phone,
            texts.CONFIRM_JOIN.format(name=f"{row.fname} {row.lname}"),
            [
                Button(P_JOIN, texts.BTN_ASK_TO_JOIN),
                Button(P_RENAME, texts.BTN_CHANGE_NAME),
            ],
        )


async def _on_name(wa: WhatsApp, row: Onboarding, kind: str, value: str) -> None:
    if kind == BUTTON:
        if value == P_PROFILE and row.profile_name:
            row.fname, row.lname = parse_name(row.profile_name)  # stored already parsed
            row.step = CONFIRM
        await _prompt(wa, row)  # also covers "Type my name" and stale buttons
        return
    parsed = parse_name(value)
    if parsed is None:
        await wa.send_text(row.phone, texts.NAME_INVALID)
        return
    row.fname, row.lname = parsed
    row.step = CONFIRM if row.lname else LNAME
    await _prompt(wa, row)


async def _on_last_name(wa: WhatsApp, row: Onboarding, kind: str, value: str) -> None:
    lname = parse_last_name(value) if kind == TEXT else None
    if lname is None:
        if kind == TEXT:
            await wa.send_text(row.phone, texts.NAME_INVALID)
        else:
            await _prompt(wa, row)
        return
    row.lname = lname
    row.step = CONFIRM
    await _prompt(wa, row)


async def _on_confirm(
    db: AsyncSession,
    wa: WhatsApp,
    backend: Backend,
    row: Onboarding,
    kind: str,
    value: str,
) -> None:
    word = value.strip().lower().strip(".!") if kind == TEXT else ""
    if value == P_JOIN or word in texts.YES_WORDS or word == "ask to join":
        await _join(db, wa, backend, row)
    elif value == P_RENAME or word in ("no", "change", "change name", "change my name"):
        row.step, row.fname, row.lname = NAME, None, None
        await _prompt(wa, row)
    else:
        await _prompt(wa, row)


async def _join(
    db: AsyncSession, wa: WhatsApp, backend: Backend, row: Onboarding
) -> None:
    try:
        await backend.join(row.phone, row.fname, row.lname)
    except ApiError as e:
        if e.status == 409:  # phone_taken: a second device or a double tap
            await db.delete(row)
            await wa.send_text(row.phone, texts.JOIN_ALREADY)
            return
        if e.status == 422:
            row.step, row.fname, row.lname = NAME, None, None
            await wa.send_text(row.phone, texts.NAME_INVALID)
            return
        raise
    await db.delete(row)
    await wa.send_text(row.phone, texts.JOIN_SENT)
