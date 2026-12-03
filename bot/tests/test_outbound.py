from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert

from src import texts
from src.models import Contact
from src.outbound import OUTSIDE_WINDOW, Dispatcher, render
from src.whatsapp.client import WhatsAppError
from tests.conftest import say, tap
from tests.fakes import ADMIN_PERMS

ADMIN = "+15554440001"
NEW = "+15554440009"


def _item(type_, data=None, message="plain message", phone=ADMIN, fname="Ann"):
    return {
        "id": 7,
        "type": type_,
        "message": message,
        "data": data,
        "entity": {"type": "user", "id": 3},
        "recipient": {"user_id": 1, "phone": phone, "fname": fname, "status": "active"},
    }


async def _window(deps, phone, hours_ago):
    async with deps.sessions() as db:
        at = datetime.now(UTC) - timedelta(hours=hours_ago)
        await db.execute(
            insert(Contact)
            .values(phone=phone, last_inbound_at=at)
            .on_conflict_do_update(
                index_elements=["phone"], set_={"last_inbound_at": at}
            )
        )
        await db.commit()


# --- rendering ---


def test_join_request_renders_with_approve_deny_buttons():
    body, buttons = render(
        _item(
            "member.join_requested",
            {"name": "Priya Shah", "phone": "+15550001", "user_id": 3},
        )
    )
    assert body.startswith(
        "Priya Shah (+15550001) wants to join the household ordering chat."
    )
    assert [(b.id, b.title) for b in buttons] == [
        ("approve:3", "Approve"),
        ("deny:3", "Deny"),
    ]


def test_approval_renders_the_welcome():
    body, buttons = render(_item("member.approved", {"fname": "Priya"}))
    assert (
        body
        == 'Welcome, Priya! You can now add things to the shared cart. Say "help" to see how.'
    )
    assert buttons is None


def test_denial_renders_fixed_text():
    assert render(_item("member.denied", {"fname": "Priya"})) == (texts.DENIED, None)


def test_other_types_are_plain_text():
    assert render(
        _item("cart.created", {"title": "Dec"}, message="A new cart: Dec")
    ) == ("A new cart: Dec", None)


def test_join_request_without_user_id_falls_back_to_text():
    assert render(_item("member.join_requested", {}, message="x asked")) == (
        "x asked",
        None,
    )


# --- delivery ---


async def test_inside_window_sends_and_reports_sent(deps):
    await _window(deps, ADMIN, hours_ago=1)
    await Dispatcher(deps).deliver(_item("cart.created", message="A new cart"))
    [sent] = deps.wa.sent
    assert (sent.phone, sent.body) == (ADMIN, "A new cart")
    assert deps.backend.results == [(7, "sent", sent.id, None)]


async def test_outside_window_reports_failed_without_sending(deps):
    await _window(deps, ADMIN, hours_ago=25)
    await Dispatcher(deps).deliver(_item("cart.created"))
    assert deps.wa.sent == []
    assert deps.backend.results == [(7, "failed", None, OUTSIDE_WINDOW)]


async def test_never_messaged_counts_as_outside_window(deps):
    await Dispatcher(deps).deliver(_item("cart.created"))
    assert deps.backend.results == [(7, "failed", None, OUTSIDE_WINDOW)]


async def test_window_has_a_safety_margin(deps):
    await _window(deps, ADMIN, hours_ago=23.97)
    await Dispatcher(deps).deliver(_item("cart.created"))
    assert deps.backend.results[0][1] == "failed"


async def test_whatsapp_error_reports_failed(deps):
    await _window(deps, ADMIN, hours_ago=1)
    deps.wa.fail_next = WhatsAppError(400, "131047 Re-engagement message")
    await Dispatcher(deps).deliver(_item("cart.created"))
    assert deps.backend.results == [(7, "failed", None, "131047 Re-engagement message")]


async def test_run_once_claims_and_delivers_all(deps):
    deps.backend.add(ADMIN, perms=ADMIN_PERMS)
    await _window(deps, ADMIN, hours_ago=0)
    await deps.backend.join(NEW, "Priya", "Shah")
    assert await Dispatcher(deps).run_once() == 1
    assert await Dispatcher(deps).run_once() == 0


# --- M9 exit criterion: ask to join, Admin approves by button, member welcomed ---


async def test_sign_up_approval_and_welcome_end_to_end(deps, worker):
    deps.backend.add(ADMIN, "Ann", "Admin", perms=ADMIN_PERMS)
    dispatcher = Dispatcher(deps)
    await say(deps, worker, ADMIN, "hi")  # Admin's 24-hour window is open

    await say(deps, worker, NEW, "hello", profile_name="Priya Shah")
    await tap(deps, worker, NEW, "onboard:profile")
    [thanks] = await tap(deps, worker, NEW, "onboard:join")
    assert thanks.body == texts.JOIN_SENT

    deps.wa.clear()
    await dispatcher.run_once()
    [ask] = deps.wa.to(ADMIN)
    assert ask.body.startswith("Priya Shah (+15554440009) wants to join")
    [approve, _deny] = ask.payloads

    [done] = await tap(deps, worker, ADMIN, approve)
    assert (
        done.body == "Done: Priya Shah is approved. I've sent them a welcome message."
    )

    await dispatcher.run_once()
    [welcome] = deps.wa.to(NEW)
    assert welcome.body.startswith("Welcome, Priya!")
    assert [r[1] for r in deps.backend.results] == ["sent", "sent"]

    [r] = await say(deps, worker, NEW, "hi again")
    assert r.body == texts.COMING_SOON
