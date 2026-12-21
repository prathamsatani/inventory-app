"""The agent (design 7.4-7.14): loop, confirmation gate, pseudonyms, pacing."""

import pytest

from src import texts
from src.agent import llm
from src.agent.llm import LlmUnavailable, QuotaExhausted, Reply
from src.agent.loop import PHOTO_PLACEHOLDER, whatsapp_format
from src.backend import BackendUnavailable
from src.whatsapp.client import WhatsAppError
from tests.conftest import make_settings, receive, say, tap
from tests.fakes import ADMIN_PERMS, calls, text

ME = "+15556660001"
BOB = "+15556660002"


def setup(deps, perms=None):
    me = deps.backend.add(ME, "Mia", "Member", **({"perms": perms} if perms else {}))
    deps.backend.open_cart()
    oat = deps.backend.product("Oat milk")
    return me, oat


def tool_responses(deps) -> list[dict]:
    """The latest function responses in the stored conversation."""
    for turn in reversed(deps.store.conversation(ME)["contents"]):
        found = [
            p["function_response"]["response"]
            for p in turn["parts"]
            if "function_response" in p
        ]
        if found:
            return found
    return []


# --- the gate (7.6) --------------------------------------------------------------------


async def test_add_item_waits_for_confirm_then_runs_once(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(
        calls(("search_products", {"query": "oat milk"})),
        calls(("add_item", {"product_id": oat, "quantity": 2})),
    )
    [ask] = await say(deps, worker, ME, "add 2 oat milks")
    assert ask.body.startswith(
        "Add 2 x Oat milk ($3.49 each) to Weekly groceries (Pooja)."
    )
    assert ask.payloads[0].startswith("confirm:")
    assert deps.backend.lines == []  # nothing changed yet
    assert tool_responses(deps) == [{"status": "awaiting_confirmation"}]

    [done] = await tap(deps, worker, ME, ask.payloads[0])
    assert done.body == "Done. Added 2 x Oat milk to Weekly groceries."
    assert [(ln["product_id"], ln["quantity"]) for ln in deps.backend.lines] == [
        (oat, 2)
    ]

    [again] = await tap(deps, worker, ME, ask.payloads[0])  # double tap
    assert again.body == texts.EXPIRED
    assert deps.backend.lines[0]["quantity"] == 2


async def test_yes_word_confirms(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    await say(deps, worker, ME, "one oat milk")
    [done] = await say(deps, worker, ME, "Yes!")
    assert done.body == "Done. Added 1 x Oat milk to Weekly groceries."
    assert len(deps.llm.requests) == 1  # the yes never went to the model


async def test_yes_does_not_confirm_a_summary_that_failed_to_send(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    deps.wa.fail_next = WhatsAppError(500, "send failed")
    await say(deps, worker, ME, "one oat milk")
    await say(deps, worker, ME, "yes")
    assert deps.backend.lines == []


async def test_a_write_whose_check_hits_an_outage_is_listed_as_not_added(
    deps, worker, monkeypatch
):
    _, oat = setup(deps)
    eggs, real = deps.backend.product("Eggs"), deps.backend.call

    async def down_on_second_product(method, path, **kw):
        if path == f"/products/{eggs}":
            raise BackendUnavailable("ReadTimeout")
        return await real(method, path, **kw)

    monkeypatch.setattr(deps.backend, "call", down_on_second_product)
    deps.llm.then(
        calls(
            ("add_item", {"product_id": oat, "quantity": 1}),
            ("add_item", {"product_id": eggs, "quantity": 1}),
        )
    )
    [ask] = await say(deps, worker, ME, "oat milk and eggs")
    assert texts.ERRORS["server"] in ask.body


async def test_cancel_and_no_change(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    [ask] = await say(deps, worker, ME, "one oat milk")
    [r] = await tap(deps, worker, ME, ask.payloads[1])
    assert r.body == texts.CANCELLED
    assert deps.backend.lines == []


async def test_another_message_cancels_the_waiting_change(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    [ask] = await say(deps, worker, ME, "one oat milk")
    await say(deps, worker, ME, "actually what's in the cart?")
    assert "actually what's in the cart?" in deps.llm.last_text()
    [late] = await tap(deps, worker, ME, ask.payloads[0])
    assert late.body == texts.EXPIRED
    assert deps.backend.lines == []


async def test_failed_check_goes_back_to_the_model(deps, worker):
    setup(deps)
    gone = deps.backend.product("Old soap", active=False)
    deps.llm.then(
        calls(("add_item", {"product_id": gone, "quantity": 1})),
        text("Sorry, that soap is gone."),
    )
    [r] = await say(deps, worker, ME, "add the old soap")
    assert r.body == "Sorry, that soap is gone."
    assert tool_responses(deps) == [{"error": "Old soap is no longer available."}]


async def test_backend_error_at_confirm_is_reported_in_plain_words(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    [ask] = await say(deps, worker, ME, "one oat milk")
    from src.backend import ApiError

    deps.backend.fail["POST /items"] = ApiError(
        409, {"code": "cart_closed", "message": "closed"}
    )
    [r] = await tap(deps, worker, ME, ask.payloads[0])
    assert r.body.startswith("That didn't work:")
    assert texts.ERRORS["cart_closed"] in r.body


async def test_two_changes_in_one_confirmation(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(
        calls(
            ("add_item", {"product_id": oat, "quantity": 1}),
            (
                "request_item",
                {"name": "dish soap", "quantity": 1, "price": 2.5, "vendor": "1"},
            ),
        )
    )
    [ask] = await say(deps, worker, ME, "oat milk and dawn dish soap")
    assert "Weekly groceries (Pooja)\n  - 1 x Oat milk ($3.49 each)\n" in ask.body
    assert "  - Add: 1 x “dish soap” at $2.50 each — Costco" in ask.body
    [done] = await tap(deps, worker, ME, ask.payloads[0])
    assert done.body.startswith(
        "Done. Added 1 x Oat milk to Weekly groceries.\nAdded 1 x “dish soap”"
    )
    assert deps.backend.requests == [] and len(deps.backend.lines) == 2


async def test_request_with_a_shop_needs_a_price(deps, worker):
    setup(deps)
    deps.llm.then(
        calls(("request_item", {"name": "soap", "quantity": 1, "vendor": "1"})),
        text("How much is it?"),
    )
    await say(deps, worker, ME, "soap from costco")
    [resp] = [
        p["function_response"]["response"]
        for p in deps.store.conversation(ME)["contents"][-2]["parts"]
    ]
    assert "cost" in resp["error"] and deps.backend.lines == []


async def test_member_cannot_change_someone_elses_line(deps, worker):
    setup(deps)
    bob = deps.backend.add(BOB, "Bob", "Brown")
    deps.backend.lines.append(
        {"id": 100, "owner": bob.id, "product_id": 1, "quantity": 3}
    )
    deps.llm.then(
        calls(("remove_item", {"item_id": 100})),
        text("I can't remove that one."),
    )
    await say(deps, worker, ME, "remove the oat milk")
    assert tool_responses(deps) == [{"error": texts.ERRORS["not_yours"]}]


# --- tools by permission (7.5) ---------------------------------------------------------


async def test_member_is_not_offered_admin_tools(deps, worker):
    setup(deps)
    deps.llm.then(calls(("checkout", {"cart_id": 7})), text("I can't do that."))
    await say(deps, worker, ME, "check out the cart")
    offered = deps.llm.requests[0]["tools"]
    assert "add_item" in offered and "checkout" not in offered
    assert tool_responses(deps) == [{"error": "That tool isn't available."}]


async def test_admin_is_offered_admin_tools(deps, worker):
    setup(deps, perms=ADMIN_PERMS)
    await say(deps, worker, ME, "hi")
    offered = deps.llm.requests[0]["tools"]
    assert {"checkout", "open_cart", "resolve_request", "send_console_link"} <= set(
        offered
    )
    assert "cancel_cart" not in offered  # cart:delete is Superadmin only


# --- pseudonyms (7.14) -----------------------------------------------------------------


async def test_names_never_reach_the_model(deps, worker):
    _, oat = setup(deps)
    bob = deps.backend.add(BOB, "Bob", "Brown")
    deps.backend.lines.append(
        {"id": 100, "owner": bob.id, "product_id": oat, "quantity": 3}
    )
    deps.llm.then(
        calls(("get_carts", {"cart_id": 7})),
        text(f"[[M{bob.id}]] wants 3 oat milks. [[M99]] wants nothing."),
    )
    [r] = await say(deps, worker, ME, "what's in the cart?")
    sent_to_model = str(deps.llm.requests)
    assert "Bob" not in sent_to_model and "Brown" not in sent_to_model
    assert "Mia" not in sent_to_model
    assert f"[[M{bob.id}]]" in sent_to_model
    assert r.body == "Bob wants 3 oat milks.  wants nothing."  # unknown token dropped


# --- choices (7.8) ---------------------------------------------------------------------


async def test_choice_list_and_pick(deps, worker):
    setup(deps)
    options = [{"title": f"Milk {i}"} for i in range(4)]
    deps.llm.then(
        calls(("ask_user_to_choose", {"question": "Which milk?", "options": options})),
        text("Got it."),
    )
    [ask] = await say(deps, worker, ME, "milk")
    assert [r.title for r in ask.rows] == ["Milk 0", "Milk 1", "Milk 2", "Milk 3"]
    await tap(deps, worker, ME, ask.rows[2].id)
    assert "I pick Milk 2" in deps.llm.last_text()


async def test_three_short_choices_are_buttons(deps, worker):
    setup(deps)
    options = [{"title": "Small"}, {"title": "Large"}]
    deps.llm.then(
        calls(("ask_user_to_choose", {"question": "Size?", "options": options}))
    )
    [ask] = await say(deps, worker, ME, "milk")
    assert [b.title for b in ask.buttons] == ["Small", "Large"]


# --- failure modes and pacing (7.12) ---------------------------------------------------


async def test_expired_token_is_refreshed_once(deps, worker):
    me, _ = setup(deps)
    deps.backend.expired_tokens.add(f"tok-{me.id}")
    deps.llm.then(calls(("get_carts", {})), text("Here it is."))
    [r] = await say(deps, worker, ME, "cart?")
    assert r.body == "Here it is."
    assert "error" not in tool_responses(deps)[0]


async def test_quota_falls_back_to_the_second_model(deps, worker):
    setup(deps)
    deps.llm.then(QuotaExhausted("lite"), text("From the fallback."))
    [r] = await say(deps, worker, ME, "hello")
    assert r.body == "From the fallback."
    assert [q["model"] for q in deps.llm.requests] == [
        deps.settings.llm_model,
        deps.settings.llm_fallback_model,
    ]
    assert "hello" in str(deps.llm.requests[1]["contents"])


async def test_both_models_out_of_quota(deps, worker):
    setup(deps)
    deps.llm.then(QuotaExhausted("lite"), QuotaExhausted("flash"))
    [r] = await say(deps, worker, ME, "hello")
    assert r.body == texts.QUOTA_OUT


async def test_model_down_and_blocked(deps, worker):
    setup(deps)
    deps.llm.then(LlmUnavailable("ServerError"))
    [r] = await say(deps, worker, ME, "hello")
    assert r.body == texts.LLM_DOWN
    deps.llm.then(Reply(None, blocked=True))
    [r] = await say(deps, worker, ME, "hello again")
    assert r.body == texts.BLOCKED


async def test_too_many_model_calls(deps, worker):
    setup(deps)
    deps.settings = make_settings(llm_max_calls=2)
    deps.llm.then(calls(("get_carts", {})), calls(("get_carts", {})))
    [r] = await say(deps, worker, ME, "loop forever")
    assert r.body == texts.STUCK


async def test_backend_down_in_a_tool_keeps_the_conversation_usable(deps, worker):
    setup(deps)
    deps.backend.fail["GET /carts/open"] = BackendUnavailable("ConnectError")
    deps.llm.then(calls(("get_carts", {})), text("Try again later."))
    [r] = await say(deps, worker, ME, "cart?")
    assert r.body == "Try again later."
    assert tool_responses(deps) == [{"error": texts.ERRORS["server"]}]


async def test_busy_minute_is_unavailable_and_keeps_the_daily_quota(deps, monkeypatch):
    monkeypatch.setattr(llm, "SLOT_WAIT_SECONDS", -1)
    taken = []
    monkeypatch.setattr(
        deps.store, "take_quota", lambda key, *_: taken.append(key) or "#d#" in key
    )
    gemini = llm.Gemini.__new__(llm.Gemini)
    gemini.settings, gemini.store = deps.settings, deps.store
    with pytest.raises(LlmUnavailable):
        await gemini._slot(deps.settings.llm_model)
    assert not any("#d#" in k for k in taken)


def test_free_tier_counter_stops_at_the_limit(deps):
    assert [deps.store.take_quota("m#1", 2, 60) for _ in range(3)] == [
        True,
        True,
        False,
    ]


# --- memory, photos, secrets (7.7, 7.9) ------------------------------------------------


async def test_conversation_continues_and_start_over(deps, worker):
    setup(deps)
    await say(deps, worker, ME, "first")
    await say(deps, worker, ME, "second")
    contents = deps.llm.requests[-1]["contents"]
    assert "first" in str(contents) and contents[-1]["parts"][-1]["text"] == "second"
    assert "[Context from the app" in str(contents[0])  # once, at the start

    [r] = await say(deps, worker, ME, "start over")
    assert r.body == texts.STARTED_OVER
    await say(deps, worker, ME, "third")
    assert "first" not in str(deps.llm.requests[-1]["contents"])


async def test_photo_goes_to_the_model_but_is_not_kept(deps, worker):
    setup(deps)
    await receive(deps, worker, ME, "image", id="MEDIA1", caption="this one")
    sent = str(deps.llm.requests[-1]["contents"])
    assert "inline_data" in sent and "this one" in sent
    stored = str(deps.store.conversation(ME))
    assert "inline_data" not in stored and PHOTO_PLACEHOLDER in stored


async def test_unreadable_photo(deps, worker):
    setup(deps)
    await receive(deps, worker, ME, "image", id="broken")
    assert deps.wa.to(ME)[-1].body == texts.PHOTO_FAILED


async def test_console_link_never_enters_the_model(deps, worker):
    setup(deps, perms=ADMIN_PERMS)
    deps.llm.then(calls(("send_console_link", {})), text("Sent you the link."))
    replies = await say(deps, worker, ME, "I need the console")
    assert "token=SECRET" in replies[0].body
    assert replies[-1].body == "Sent you the link."
    assert "SECRET" not in str(deps.llm.requests)


def test_whatsapp_format():
    assert whatsapp_format("## Cart\n**Oat milk** x2") == "Cart\n*Oat milk* x2"


def test_retry_delay_reads_google_retry_info():
    from src.agent.llm import _retry_delay

    assert _retry_delay("{'@type': '…RetryInfo', 'retryDelay': '17s'}") == 18
    assert _retry_delay('{"retryDelay": "55s"}') == 30  # capped to fit a turn
    assert _retry_delay("no retry info") == 20


async def test_request_for_a_catalog_product_adds_it_at_the_catalog_price(deps, worker):
    _, oat = setup(deps)
    deps.llm.then(
        calls(
            (
                "request_item",
                {"name": "oat MILK", "quantity": 1, "price": 0.5, "vendor": "1"},
            )
        )
    )
    [ask] = await say(deps, worker, ME, "oat milk from costco, 50 cents")
    assert "at $3.49 each" in ask.body
    await tap(deps, worker, ME, ask.payloads[0])
    [ln] = deps.backend.lines
    assert ln["product_id"] == oat


async def test_request_keeps_brand_and_takes_a_zero_price(deps, worker):
    setup(deps)
    deps.llm.then(
        calls(
            (
                "request_item",
                {
                    "name": "olive oil",
                    "brand": "Kirkland",
                    "quantity": 1,
                    "price": 0,
                    "estimated_price": 9,
                    "vendor": "1",
                },
            )
        )
    )
    [ask] = await say(deps, worker, ME, "free kirkland olive oil sample from costco")
    assert "“Kirkland olive oil” at $0.00 each" in ask.body
