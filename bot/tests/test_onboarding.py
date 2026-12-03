from datetime import timedelta

from sqlalchemy import update

from src import texts
from src.models import Onboarding
from src.onboarding import (
    P_JOIN,
    P_PROFILE,
    P_RENAME,
    P_TYPE,
    parse_last_name,
    parse_name,
)
from tests.conftest import receive, say, tap

NEW = "+15552220001"


# --- name parsing ---


def test_two_words_are_first_and_last():
    assert parse_name("Priya Shah") == ("Priya", "Shah")


def test_one_word_has_no_last_name():
    assert parse_name("Priya") == ("Priya", None)


def test_lowercase_name_is_capitalised():
    assert parse_name("priya shah") == ("Priya", "Shah")


def test_mixed_case_is_kept():
    assert parse_name("Pieter van der Berg") == ("Pieter", "van der Berg")


def test_common_lead_ins_are_dropped():
    assert parse_name("Hi, my name is Priya Shah") == ("Priya", "Shah")
    assert parse_name("I'm Priya Shah.") == ("Priya", "Shah")


def test_apostrophes_hyphens_and_other_scripts_allowed():
    assert parse_name("Seán O'Neil-Ross") == ("Seán", "O'Neil-Ross")
    assert parse_name("Олена Коваль") == ("Олена", "Коваль")


def test_not_names_are_rejected():
    for bad in (
        "",
        "   ",
        "123",
        "Priya 2",
        "add 2 rice please to the cart now ok",
        "hello!!! 😀",
        "a@b.com",
        "-",
        "x" * 51 + " Shah",
    ):
        assert parse_name(bad) is None, bad


def test_last_name_keeps_all_words():
    assert parse_last_name("van der Berg") == "van der Berg"
    assert parse_last_name("42") is None


# --- the state machine ---


async def test_first_message_greets_and_asks_for_name(deps, worker):
    replies = await say(deps, worker, NEW, "add 2 rice")
    assert len(replies) == 1
    assert replies[0].body.startswith("Hi! I'm the household ordering assistant.")
    assert "first and last name" in replies[0].body
    assert replies[0].buttons is None


async def test_profile_name_is_offered_as_a_button(deps, worker):
    [greet] = await say(deps, worker, NEW, "hi", profile_name="Priya Shah")
    assert greet.payloads == [P_PROFILE, P_TYPE]
    assert greet.buttons[0].title == 'Use "Priya Shah"'


async def test_long_profile_name_gets_a_short_button_title(deps, worker):
    [greet] = await say(deps, worker, NEW, "hi", profile_name="Maximiliana Oppenheimer")
    assert greet.buttons[0].title == texts.BTN_USE_PROFILE_SHORT
    assert "Maximiliana Oppenheimer" in greet.body


async def test_one_word_profile_name_is_not_offered(deps, worker):
    [greet] = await say(deps, worker, NEW, "hi", profile_name="Priya")
    assert greet.buttons is None


async def test_full_sign_up_by_typing(deps, worker):
    await say(deps, worker, NEW, "hello")
    [confirm] = await say(deps, worker, NEW, "Priya Shah")
    assert "Ask to join as *Priya Shah*?" in confirm.body
    assert "Google may use them" in confirm.body  # FR-ONB-3 notice
    assert "18 or older" in confirm.body
    assert confirm.payloads == [P_JOIN, P_RENAME]
    [done] = await tap(deps, worker, NEW, P_JOIN)
    assert done.body == texts.JOIN_SENT
    joined = [u for u in deps.backend.users.values() if u.phone == NEW]
    assert [(u.fname, u.lname, u.status) for u in joined] == [
        ("Priya", "Shah", "pending")
    ]
    async with deps.sessions() as db:
        assert await db.get(Onboarding, NEW) is None


async def test_sign_up_with_profile_button(deps, worker):
    await say(deps, worker, NEW, "hi", profile_name="Priya Shah")
    [confirm] = await tap(deps, worker, NEW, P_PROFILE)
    assert "*Priya Shah*" in confirm.body
    await say(deps, worker, NEW, "yes")
    assert deps.backend.calls.count("join") == 1


async def test_type_my_name_button_asks_for_name(deps, worker):
    await say(deps, worker, NEW, "hi", profile_name="Priya Shah")
    [ask] = await tap(deps, worker, NEW, P_TYPE)
    assert ask.body == texts.ASK_NAME


async def test_one_word_name_asks_for_last_name(deps, worker):
    await say(deps, worker, NEW, "hi")
    [ask] = await say(deps, worker, NEW, "Priya")
    assert ask.body == "Thanks, Priya. What's your last name?"
    [confirm] = await say(deps, worker, NEW, "Shah")
    assert "*Priya Shah*" in confirm.body


async def test_unreadable_name_asks_again(deps, worker):
    await say(deps, worker, NEW, "hi")
    [again] = await say(deps, worker, NEW, "12345")
    assert again.body == texts.NAME_INVALID
    async with deps.sessions() as db:
        assert (await db.get(Onboarding, NEW)).step == "name"


async def test_change_name_starts_over(deps, worker):
    await say(deps, worker, NEW, "hi")
    await say(deps, worker, NEW, "Priya Shah")
    [ask] = await tap(deps, worker, NEW, P_RENAME)
    assert ask.body == texts.ASK_NAME
    [confirm] = await say(deps, worker, NEW, "Priya Mehta")
    assert "*Priya Mehta*" in confirm.body


async def test_other_text_at_confirm_repeats_the_question(deps, worker):
    await say(deps, worker, NEW, "hi")
    await say(deps, worker, NEW, "Priya Shah")
    [again] = await say(deps, worker, NEW, "what is this?")
    assert again.payloads == [P_JOIN, P_RENAME]
    assert "join" not in deps.backend.calls


async def test_voice_note_during_sign_up_asks_for_text(deps, worker):
    await say(deps, worker, NEW, "hi")
    before = len(deps.wa.sent)
    await receive(deps, worker, NEW, "audio", id="MEDIA", voice=True)
    replies = deps.wa.sent[before:]
    assert [r.body for r in replies] == [texts.TYPE_PLEASE, texts.ASK_NAME]


async def test_number_that_already_asked_is_told_so(deps, worker):
    await say(deps, worker, NEW, "hi")
    await say(deps, worker, NEW, "Priya Shah")
    deps.backend.add(NEW, status="pending")  # e.g. a race with another device
    # identify now says pending, so the confirm tap is answered as pending
    [reply] = await tap(deps, worker, NEW, P_JOIN)
    assert reply.body == texts.PENDING


async def test_phone_taken_on_join_is_handled(deps, worker, monkeypatch):
    await say(deps, worker, NEW, "hi")
    await say(deps, worker, NEW, "Priya Shah")
    real_identify = deps.backend.identify
    deps.backend.add(NEW, status="pending")

    async def still_unknown(phone):  # the account appeared between identify and join
        from src.backend import Identity

        return Identity("unknown") if phone == NEW else await real_identify(phone)

    monkeypatch.setattr(deps.backend, "identify", still_unknown)
    [reply] = await tap(deps, worker, NEW, P_JOIN)
    assert reply.body == texts.JOIN_ALREADY
    async with deps.sessions() as db:
        assert await db.get(Onboarding, NEW) is None


async def test_idle_sign_up_starts_again_after_a_day(deps, worker):
    await say(deps, worker, NEW, "hi")
    await say(deps, worker, NEW, "Priya Shah")
    async with deps.sessions() as db:
        await db.execute(
            update(Onboarding).values(
                updated_at=Onboarding.updated_at - timedelta(hours=25)
            )
        )
        await db.commit()
    [greet] = await say(deps, worker, NEW, "yes")
    assert greet.body.startswith("Hi! I'm")
    assert "join" not in deps.backend.calls
