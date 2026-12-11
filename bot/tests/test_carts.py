"""Several carts, one per Admin (SD v0.3 section 6): routing, grouped confirmations,
triage and ownership."""

from src.backend import ApiError
from tests.conftest import say, tap
from tests.fakes import ADMIN_PERMS, calls, text

ME = "+15556660001"
RAVI = "+15556660003"


def two_owners(deps, perms=None):
    """Mia (member, or `perms`); Pooja owns Costco with an open cart; Ravi owns
    Walmart and has no open cart."""
    me = deps.backend.add(ME, "Mia", "Member", **({"perms": perms} if perms else {}))
    deps.backend.open_cart("Groceries", target_date="2026-12-12")
    ravi = deps.backend.add(RAVI, "Ravi", "Rao", perms=ADMIN_PERMS)
    walmart = deps.backend.vendor("Walmart", owner=ravi.id)
    oat = deps.backend.product("Oat milk")
    towels = deps.backend.product("Paper towels", vendor="Walmart", vendor_id=walmart)
    return me, ravi, walmart, oat, towels


async def test_items_for_two_carts_group_and_list_what_cannot_be_added(deps, worker):
    _, _, _, oat, towels = two_owners(deps)
    deps.llm.then(
        calls(
            ("add_item", {"product_id": oat, "quantity": 4}),
            ("add_item", {"product_id": towels, "quantity": 1}),
        )
    )
    [ask] = await say(deps, worker, ME, "we need oat milk and paper towels")
    assert ask.body == (
        "I'll make these changes:\n"
        "Groceries (Pooja, target 2026-12-12)\n"
        "  - 4 x Oat milk ($3.49 each)\n\n"
        "Not added:\n"
        "- Paper towels goes in Ravi's cart, which isn't open right now.\n\n"
        "Shall I go ahead?"
    )
    [done] = await tap(deps, worker, ME, ask.payloads[0])
    assert done.body == "Done. Added 4 x Oat milk to Groceries."
    assert [ln["product_id"] for ln in deps.backend.lines] == [oat]
    assert "Ravi" not in str(deps.llm.requests)  # a token went to the model


async def test_each_item_goes_to_its_owners_cart(deps, worker):
    _, ravi, _, oat, towels = two_owners(deps)
    deps.backend.open_cart("Household", owner=ravi.id)
    deps.llm.then(
        calls(
            ("add_item", {"product_id": oat, "quantity": 1}),
            ("add_item", {"product_id": towels, "quantity": 2}),
        )
    )
    [ask] = await say(deps, worker, ME, "oat milk and 2 towels")
    assert "Groceries (Pooja, target 2026-12-12)\n  - 1 x Oat milk" in ask.body
    assert "Household (Ravi)\n  - 2 x Paper towels" in ask.body
    await tap(deps, worker, ME, ask.payloads[0])
    assert {(ln["product_id"], ln["cart_id"]) for ln in deps.backend.lines} == {
        (oat, 7),
        (towels, 8),
    }


async def test_stale_confirmation_reports_cart_changed(deps, worker):
    _, _, _, oat, _ = two_owners(deps)
    deps.llm.then(calls(("add_item", {"product_id": oat, "quantity": 1})))
    [ask] = await say(deps, worker, ME, "oat milk")
    deps.backend.fail["POST /items"] = ApiError(
        409, {"code": "cart_changed", "message": "x", "cart_id": 9, "title": "Pantry"}
    )
    [r] = await tap(deps, worker, ME, ask.payloads[0])
    assert r.body.startswith("That didn't work:")
    assert "now goes to Pantry, so nothing changed" in r.body


async def test_get_carts_shows_each_cart_and_my_lines(deps, worker):
    me, ravi, _, oat, _ = two_owners(deps)
    deps.backend.open_cart("Household", owner=ravi.id)
    deps.backend.lines.append(
        {"id": 100, "owner": me.id, "product_id": oat, "quantity": 2, "cart_id": 7}
    )
    deps.llm.then(calls(("get_carts", {})), text("ok"))
    await say(deps, worker, ME, "what's in the carts?")
    resp = next(
        p["function_response"]["response"]
        for p in deps.store.conversation(ME)["contents"][-2]["parts"]
    )
    carts = resp["open_carts"]
    assert [c["title"] for c in carts] == [
        "Groceries ([[M2]])",
        f"Household ([[M{ravi.id}]])",
    ]
    assert [x["quantity"] for x in carts[0]["my_lines"]] == [2]
    assert carts[1]["my_lines"] == []


async def test_not_sure_request_goes_to_triage_and_an_admin_routes_it(deps, worker):
    two_owners(deps)
    deps.llm.then(
        calls(
            ("request_item", {"name": "dish soap", "quantity": 2, "vendor": "not sure"})
        )
    )
    [ask] = await say(deps, worker, ME, "dish soap, not sure where")
    assert "on the list for an Admin to place" in ask.body
    await tap(deps, worker, ME, ask.payloads[0])
    [t] = deps.backend.triage
    assert t["req_vendor_id"] is None and deps.backend.requests == []

    # Pooja (user 2) takes it for Costco, her own shop.
    deps.llm.then(
        calls(("list_triage", {})),
        calls(("route_request", {"request_id": t["id"], "to": "1"})),
    )
    [ask] = await say(deps, worker, "+15550009999", "take the soap for costco")
    assert ask.body.startswith("Move “dish soap” (x2) to your Groceries (Pooja)")
    [done] = await tap(deps, worker, "+15550009999", ask.payloads[0])
    assert "resolve it when you're ready" in done.body
    assert deps.backend.triage == [] and deps.backend.requests[0]["cart_id"] == 7


async def test_request_with_a_vendor_whose_cart_is_closed_is_refused(deps, worker):
    _, _, walmart, _, _ = two_owners(deps)
    deps.llm.then(
        calls(
            ("request_item", {"name": "soap", "quantity": 1, "vendor": str(walmart)})
        ),
        text("Ravi's cart isn't open."),
    )
    await say(deps, worker, ME, "soap from walmart")
    assert deps.backend.rest[-1][0] == "GET"  # nothing was posted


async def test_admin_checks_out_own_cart_and_cannot_check_out_anothers(deps, worker):
    _, ravi, _, oat, _ = two_owners(deps)
    deps.backend.open_cart("Household", owner=ravi.id)
    deps.backend.lines.append(
        {"id": 100, "owner": 1, "product_id": oat, "quantity": 1, "cart_id": 7}
    )
    deps.llm.then(calls(("checkout", {"cart_id": 7})), text("Only Pooja can."))
    await say(deps, worker, RAVI, "check out the groceries")
    [resp] = [
        p["function_response"]["response"]
        for p in deps.store.conversation(RAVI)["contents"][-2]["parts"]
    ]
    assert "only they can do that" in resp["error"]
    assert "Pooja" not in resp["error"]


async def test_superadmin_checking_out_another_cart_sees_whose(deps, worker):
    _, ravi, _, oat, _ = two_owners(deps)
    deps.backend.users[ravi.id].permissions = ADMIN_PERMS | {"cart:manage_all"}
    deps.backend.lines.append(
        {"id": 100, "owner": 1, "product_id": oat, "quantity": 1, "cart_id": 7}
    )
    deps.llm.then(calls(("checkout", {"cart_id": 7})))
    [ask] = await say(deps, worker, RAVI, "check out pooja's cart")
    assert ask.body.startswith("Check out Groceries (Pooja) (not your cart):")


async def test_admin_actions_default_to_own_cart(deps, worker):
    _, _ravi, _, _, _ = two_owners(deps)
    deps.llm.then(calls(("checkout", {})), text("You have no open cart."))
    await say(deps, worker, RAVI, "check out")
    [resp] = [
        p["function_response"]["response"]
        for p in deps.store.conversation(RAVI)["contents"][-2]["parts"]
    ]
    assert resp == {"error": "You don't have an open cart. Open one first."}
