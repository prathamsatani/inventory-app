import asyncio

from sqlalchemy import func, select

from src import texts
from src.inbound import InboundWorker
from src.models import InboundMessage
from tests.conftest import make_settings, receive, say, tap
from tests.fakes import ADMIN_PERMS

ADMIN = "+15553330001"
ADMIN2 = "+15553330002"
MEMBER = "+15553330003"
NEW = "+15553330009"


# --- routing by account state (design 7.2) ---


async def test_pending_gets_fixed_reply(deps, worker):
    deps.backend.add(NEW, status="pending")
    [r] = await say(deps, worker, NEW, "hello?")
    assert r.body == texts.PENDING


async def test_denied_gets_fixed_reply(deps, worker):
    deps.backend.add(NEW, status="denied")
    [r] = await say(deps, worker, NEW, "hello?")
    assert r.body == texts.DENIED


async def test_deactivated_gets_fixed_reply(deps, worker):
    deps.backend.add(NEW, status="deactivated")
    [r] = await say(deps, worker, NEW, "hello?")
    assert r.body == texts.DEACTIVATED


async def test_active_member_gets_coming_soon_until_m10(deps, worker):
    deps.backend.add(MEMBER)
    [r] = await say(deps, worker, MEMBER, "add 2 rice")
    assert r.body == texts.COMING_SOON


async def test_voice_message_gets_not_supported(deps, worker):
    deps.backend.add(MEMBER)
    await receive(deps, worker, MEMBER, "audio", id="M1", voice=True)
    assert deps.wa.to(MEMBER)[-1].body == texts.VOICE_NOT_SUPPORTED


async def test_sticker_gets_unsupported(deps, worker):
    deps.backend.add(MEMBER)
    await receive(deps, worker, MEMBER, "sticker", id="M1")
    assert deps.wa.to(MEMBER)[-1].body == texts.UNSUPPORTED


async def test_reaction_is_ignored_silently(deps, worker):
    deps.backend.add(MEMBER)
    await receive(deps, worker, MEMBER, "reaction", message_id="x", emoji="👍")
    assert deps.wa.sent == []
    assert "identify" not in deps.backend.calls


async def test_messages_are_marked_read(deps, worker):
    deps.backend.add(MEMBER)
    m = await receive(deps, worker, MEMBER, body="hi")
    assert deps.wa.read == [m["id"]]


async def test_processed_messages_are_marked(deps, worker):
    deps.backend.add(MEMBER)
    m = await receive(deps, worker, MEMBER, body="hi")
    async with deps.sessions() as db:
        assert (await db.get(InboundMessage, m["id"])).processed_at is not None


# --- Approve / Deny buttons (design 7.8) ---


def _pending_request(deps):
    admin = deps.backend.add(ADMIN, "Ann", "Admin", perms=ADMIN_PERMS)
    new = deps.backend.add(NEW, "Priya", "Shah", status="pending")
    return admin, new


async def test_admin_approves_by_button(deps, worker):
    _, new = _pending_request(deps)
    [r] = await tap(deps, worker, ADMIN, f"approve:{new.id}")
    assert r.body == "Done: Priya Shah is approved. I've sent them a welcome message."
    assert new.status == "active"


async def test_admin_denies_by_button(deps, worker):
    _, new = _pending_request(deps)
    [r] = await tap(deps, worker, ADMIN, f"deny:{new.id}")
    assert r.body == "Done: Priya Shah's request was denied. I've let them know."
    assert new.status == "denied"


async def test_second_admin_is_told_who_decided_first(deps, worker):
    _, new = _pending_request(deps)
    deps.backend.add(ADMIN2, "Ben", "Boss", perms=ADMIN_PERMS)
    await tap(deps, worker, ADMIN, f"approve:{new.id}")
    [r] = await tap(deps, worker, ADMIN2, f"deny:{new.id}")
    assert r.body == "Ann Admin already approved this request."
    assert new.status == "active"


async def test_double_tap_by_same_admin(deps, worker):
    _, new = _pending_request(deps)
    await tap(deps, worker, ADMIN, f"approve:{new.id}")
    [r] = await tap(deps, worker, ADMIN, f"approve:{new.id}")
    assert r.body == "You already approved this request."


async def test_member_without_permission_cannot_approve(deps, worker):
    _, new = _pending_request(deps)
    deps.backend.add(MEMBER)
    [r] = await tap(deps, worker, MEMBER, f"approve:{new.id}")
    assert r.body == texts.NO_PERMISSION
    assert new.status == "pending"
    assert "decide_join" not in deps.backend.calls


async def test_approving_a_vanished_request(deps, worker):
    deps.backend.add(ADMIN, perms=ADMIN_PERMS)
    [r] = await tap(deps, worker, ADMIN, "approve:999")
    assert r.body == texts.DECISION_GONE


async def test_malformed_button_payload_is_not_a_decision(deps, worker):
    deps.backend.add(ADMIN, perms=ADMIN_PERMS)
    [r] = await tap(deps, worker, ADMIN, "approve:abc")
    assert r.body == texts.COMING_SOON
    assert "decide_join" not in deps.backend.calls


async def test_admin_message_shows_waiting_join_requests(deps, worker):
    _, new = _pending_request(deps)
    replies = await say(deps, worker, ADMIN, "hi")
    assert replies[0].body == texts.JOIN_REQUESTS_WAITING_ONE
    assert replies[1].body.startswith("Priya Shah (+15553330009) wants to join")
    assert "outside the EEA, the UK and Switzerland" in replies[1].body
    assert replies[1].payloads == [f"approve:{new.id}", f"deny:{new.id}"]
    assert replies[2].body == texts.COMING_SOON


async def test_admin_with_nothing_waiting_gets_just_the_reply(deps, worker):
    deps.backend.add(ADMIN, perms=ADMIN_PERMS)
    replies = await say(deps, worker, ADMIN, "hi")
    assert [r.body for r in replies] == [texts.COMING_SOON]


# --- rate limit (NFR-SEC-11) ---


async def test_rate_limit_warns_once_then_ignores(deps):
    deps.settings = make_settings(rate_limit_count=3)
    worker = InboundWorker(deps)
    deps.backend.add(MEMBER)
    for _ in range(6):
        await receive(deps, worker, MEMBER, body="hi")
    bodies = [s.body for s in deps.wa.to(MEMBER)]
    assert bodies == [texts.COMING_SOON] * 3 + [texts.SLOW_DOWN]
    assert deps.backend.calls.count("identify") == 3


# --- pipeline guarantees ---


async def _store(deps, phone, n):
    from sqlalchemy.dialects.postgresql import insert

    from tests.conftest import message

    ms = [message(phone, body=f"msg {i}") for i in range(n)]
    async with deps.sessions() as db:
        for m in ms:
            await db.execute(
                insert(InboundMessage).values(
                    wa_message_id=m["id"],
                    phone=phone,
                    type="text",
                    payload={"message": m, "profile_name": None},
                )
            )
            await db.commit()  # separate commits: distinct received_at
    return ms


async def test_one_phone_is_processed_in_order(deps, worker):
    deps.backend.add(MEMBER)
    ms = await _store(deps, MEMBER, 5)
    await worker.run_once(wait=True)
    assert deps.wa.read == [m["id"] for m in ms]


async def test_two_workers_never_process_a_message_twice(deps):
    """Advisory lock per phone: a second bot process can't interleave."""
    deps.backend.add(MEMBER)
    await _store(deps, MEMBER, 6)
    a, b = InboundWorker(deps), InboundWorker(deps)
    await asyncio.gather(a.run_once(wait=True), b.run_once(wait=True))
    await a.run_once(wait=True)
    assert len(deps.wa.read) == 6
    assert len(set(deps.wa.read)) == 6


async def test_backend_down_keeps_messages_for_later(deps, worker):
    deps.backend.add(MEMBER)
    deps.backend.down = True
    m = await receive(deps, worker, MEMBER, body="hi")
    async with deps.sessions() as db:
        assert (await db.get(InboundMessage, m["id"])).processed_at is None
    assert deps.wa.sent == []
    deps.backend.down = False
    worker._paused_until = 0  # skip the back-off
    await worker.run_once(wait=True)
    assert [s.body for s in deps.wa.to(MEMBER)] == [texts.COMING_SOON]


async def test_unexpected_error_apologises_and_moves_on(deps, worker, monkeypatch):
    deps.backend.add(MEMBER)

    async def boom(phone):
        raise RuntimeError("bug")

    monkeypatch.setattr(deps.backend, "identify", boom)
    m = await receive(deps, worker, MEMBER, body="hi")
    assert [s.body for s in deps.wa.to(MEMBER)] == [texts.APOLOGY]
    async with deps.sessions() as db:
        assert (await db.get(InboundMessage, m["id"])).processed_at is not None
        left = await db.scalar(
            select(func.count())
            .select_from(InboundMessage)
            .where(InboundMessage.processed_at.is_(None))
        )
    assert left == 0
