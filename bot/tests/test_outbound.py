from datetime import UTC, datetime, timedelta

from src import texts
from src.backend import BackendUnavailable
from src.outbound import OUTSIDE_WINDOW, Dispatcher, render
from src.whatsapp import templates
from src.whatsapp.client import WhatsAppError
from tests.conftest import say, tap
from tests.fakes import ADMIN_PERMS, FAKE_REPLY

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
    at = datetime.now(UTC) - timedelta(hours=hours_ago)
    deps.store.table.put_item(
        Item={"pk": f"CONTACT#{phone}", "last_inbound_at": int(at.timestamp())}
    )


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


async def test_backend_outage_on_a_result_does_not_stop_the_batch(deps, monkeypatch):
    await _window(deps, ADMIN, hours_ago=1)
    deps.backend.outbox += [
        {**_item("cart.created"), "id": i, "claimed": False} for i in (1, 2)
    ]
    real = deps.backend.outbox_result

    async def down_once(*args, **kw):
        monkeypatch.setattr(deps.backend, "outbox_result", real)
        raise BackendUnavailable("ReadTimeout")

    monkeypatch.setattr(deps.backend, "outbox_result", down_once)
    await Dispatcher(deps).drain()
    assert len(deps.wa.sent) == 2
    assert [r[:2] for r in deps.backend.results] == [(2, "sent")]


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
    assert r.body == FAKE_REPLY


# --- templates (design 7.10) ---

CART = _item("cart.created", data={"cart": "Weekly groceries", "by": "Ann Admin"})


async def test_approved_template_goes_out_with_the_window_closed(deps):
    deps.wa.approved.add("cart_opened")
    await Dispatcher(deps).deliver(CART)
    [sent] = deps.wa.sent
    assert sent.template == ("cart_opened", ["Weekly groceries"], ["show_cart"])
    assert deps.backend.results == [(7, "sent", sent.id, None)]


async def test_unapproved_template_falls_back_to_text_inside_the_window(deps):
    await _window(deps, ADMIN, hours_ago=1)
    await Dispatcher(deps).deliver(CART)
    [sent] = deps.wa.sent
    assert sent.template is None and sent.body == "plain message"


async def test_unapproved_template_outside_the_window_reports_metas_error(deps):
    await Dispatcher(deps).deliver(CART)
    assert deps.wa.sent == []
    assert deps.backend.results == [(7, "failed", None, "template not approved")]


async def test_join_request_template_carries_approve_deny_payloads(deps):
    deps.wa.approved.add("join_requested")
    item = _item(
        "member.join_requested",
        data={"name": "Priya Shah", "phone": NEW, "user_id": 2},
    )
    await Dispatcher(deps).deliver(item)
    [sent] = deps.wa.sent
    assert sent.template == (
        "join_requested",
        ["Priya Shah", NEW],
        ["approve:2", "deny:2"],
    )


async def test_vendor_unowned_template_carries_vendor_and_reason(deps):
    deps.wa.approved.add("vendor_unowned")
    item = _item("vendor.unowned", data={"vendor": "Costco", "why": "released"})
    await Dispatcher(deps).deliver(item)
    [sent] = deps.wa.sent
    assert sent.template == ("vendor_unowned", ["Costco", "released"], [])


def test_review_button_says_where_the_request_is():
    item = {"type": "request.submitted", "data": {"item_id": 7}}
    assert templates.button_payloads({**item, "entity": {"type": "cart", "id": 3}}) == [
        "review:cart:3"
    ]
    assert templates.button_payloads(
        {**item, "entity": {"type": "triage", "id": 7}}
    ) == ["review:triage"]
