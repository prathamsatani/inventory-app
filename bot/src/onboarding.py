"""Sign-up state machine for unknown numbers (design 7.3). Plain code, no LLM.

(first message) -> NAME -> [LNAME] -> CONFIRM -> POST /internal/join

With forms on, the greeting is the join form (src/forms.py) instead; typing a name
still works, and a submitted form joins at once (its opt-in replaces CONFIRM).
"""

import re
import time

from src import forms, texts
from src.backend import ApiError, Backend
from src.store import ONBOARDING_IDLE, Onboarding, Store
from src.whatsapp.client import TITLE_MAX, Button, WhatsApp
from src.whatsapp.webhook import BUTTON, FORM, TEXT

NAME, LNAME, CONFIRM = "name", "lname", "confirm"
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
    store: Store,
    wa: WhatsApp,
    backend: Backend,
    phone: str,
    kind: str,
    value: str,
    profile_name: str | None,
    forms_on: bool = False,
) -> None:
    if kind == FORM:
        await _on_form(store, wa, backend, phone, value)
        return
    row = store.onboarding(phone)
    if row is not None and row.updated_at < time.time() - ONBOARDING_IDLE:
        row = None  # idle for a day: start again (TTL removes the old row later)
    if row is None:
        await _greet(store, wa, phone, profile_name, forms_on)
        return

    if kind not in (TEXT, BUTTON):
        await wa.send_text(phone, texts.TYPE_PLEASE)
        await _prompt(wa, row)
        store.save_onboarding(row)
        return

    if row.step == NAME:
        await _on_name(wa, row, kind, value)
    elif row.step == LNAME:
        await _on_last_name(wa, row, kind, value)
    else:
        if await _on_confirm(store, wa, backend, row, kind, value):
            return  # joined (or already had an account): the row is gone
    store.save_onboarding(row)


async def _greet(
    store: Store, wa: WhatsApp, phone: str, profile_name: str | None, forms_on: bool
):
    parsed = parse_name(profile_name) if profile_name else None
    usable = " ".join(parsed) if parsed and parsed[1] else None
    store.save_onboarding(Onboarding(phone=phone, step=NAME, profile_name=usable))
    if forms_on:
        fname, lname = parsed if parsed and parsed[1] else ("", "")
        await forms.send(wa, phone, "join", {"fname": fname, "lname": lname})
    elif usable:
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
    store: Store,
    wa: WhatsApp,
    backend: Backend,
    row: Onboarding,
    kind: str,
    value: str,
) -> bool:
    """True when the row was deleted."""
    word = value.strip().lower().strip(".!") if kind == TEXT else ""
    if value == P_JOIN or word in texts.YES_WORDS or word == "ask to join":
        return await _join(store, wa, backend, row)
    if value == P_RENAME or word in ("no", "change", "change name", "change my name"):
        row.step, row.fname, row.lname = NAME, None, None
    await _prompt(wa, row)
    return False


async def _on_form(
    store: Store, wa: WhatsApp, backend: Backend, phone: str, raw: str
) -> None:
    name, answers = forms.parse(raw)
    fname = parse_last_name(str(answers.get("fname", "")))
    lname = parse_last_name(str(answers.get("lname", "")))
    if name != "join" or answers.get("agree") not in (True, "true"):
        await forms.send(wa, phone, "join", {"fname": "", "lname": ""})
        return
    if fname is None or lname is None:
        await wa.send_text(phone, texts.FORM_NAME_INVALID)
        await forms.send(wa, phone, "join", {"fname": "", "lname": ""})
        return
    row = Onboarding(phone=phone, step=CONFIRM, fname=fname, lname=lname)
    if not await _join(store, wa, backend, row):
        store.save_onboarding(row)  # 422: _join reset it to NAME and said so


async def _join(store: Store, wa: WhatsApp, backend: Backend, row: Onboarding) -> bool:
    try:
        await backend.join(row.phone, row.fname, row.lname)
    except ApiError as e:
        if e.status == 409:  # phone_taken: a second device or a double tap
            store.delete_onboarding(row.phone)
            await wa.send_text(row.phone, texts.JOIN_ALREADY)
            return True
        if e.status == 422:
            row.step, row.fname, row.lname = NAME, None, None
            await wa.send_text(row.phone, texts.NAME_INVALID)
            return False
        raise
    store.delete_onboarding(row.phone)
    await wa.send_text(row.phone, texts.JOIN_SENT)
    return True
