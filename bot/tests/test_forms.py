"""WhatsApp forms (src/forms.py): sending, and submissions that skip the Confirm."""

import json

from src import texts
from src.forms import FLOWS, FORMS
from src.whatsapp.client import flow_payload
from tests.conftest import make_settings, say, submit
from tests.fakes import ADMIN_PERMS, calls

ME = "+15557770001"
NEW = "+15557770002"


def forms_on(deps):
    deps.settings = make_settings(wa_forms=True)


def test_every_form_has_a_flow_whose_screen_matches():
    for name, f in FORMS.items():
        flow = json.loads((FLOWS / f"{name}.json").read_text())
        assert flow["screens"][0]["id"] == f.screen, name
        assert len(f.cta) <= 30


def test_flow_payload_is_sent_by_name_with_data():
    p = flow_payload("+15550001", "Body", "Open", "join", "JOIN", {"fname": "A"})
    params = p["interactive"]["action"]["parameters"]
    assert p["to"] == "15550001" and p["interactive"]["type"] == "flow"
    assert params["flow_name"] == params["flow_token"] == "join"
    assert params["flow_action_payload"] == {"screen": "JOIN", "data": {"fname": "A"}}


# --- sign-up ---


async def test_greeting_is_the_join_form_prefilled(deps, worker):
    forms_on(deps)
    [greet] = await say(deps, worker, NEW, "hi", profile_name="priya shah")
    assert greet.flow == ("join", {"fname": "Priya", "lname": "Shah"})


async def test_forms_off_keeps_the_text_greeting(deps, worker):
    [greet] = await say(deps, worker, NEW, "hi")
    assert greet.flow is None and greet.body.startswith(texts.GREET)


async def test_join_form_asks_to_join(deps, worker):
    forms_on(deps)
    await say(deps, worker, NEW, "hi")
    [sent] = await submit(
        deps, worker, NEW, "join", fname="Priya", lname="Shah", agree=True
    )
    assert sent.body == texts.JOIN_SENT
    u = deps.backend._by_phone(NEW)
    assert (u.fname, u.lname, u.status) == ("Priya", "Shah", "pending")


async def test_join_form_with_bad_name_is_sent_again(deps, worker):
    forms_on(deps)
    err, again = await submit(
        deps, worker, NEW, "join", fname="123", lname="x", agree=True
    )
    assert err.body == texts.FORM_NAME_INVALID and again.flow[0] == "join"
    assert deps.backend._by_phone(NEW) is None


async def test_join_form_without_opt_in_does_not_join(deps, worker):
    forms_on(deps)
    [again] = await submit(deps, worker, NEW, "join", fname="Priya", lname="Shah")
    assert again.flow[0] == "join" and deps.backend._by_phone(NEW) is None


# --- members and Admins ---


async def test_model_can_open_the_request_form(deps, worker):
    forms_on(deps)
    deps.backend.add(ME, "Mia", "Member")
    deps.llm.then(calls(("open_form", {"form": "request_item"})))
    sent = await say(deps, worker, ME, "I need something that's not in the catalog")
    assert sent[0].flow == ("request_item", {})
    assert "open_form" in deps.llm.requests[0]["tools"]


async def test_open_form_is_not_offered_when_forms_are_off(deps, worker):
    deps.backend.add(ME, "Mia", "Member")
    await say(deps, worker, ME, "hi")
    assert "open_form" not in deps.llm.requests[0]["tools"]


async def test_request_form_runs_without_confirm(deps, worker):
    forms_on(deps)
    deps.backend.add(ME, "Mia", "Member")
    deps.backend.open_cart()
    [done] = await submit(
        deps,
        worker,
        ME,
        "request_item",
        name="Dish soap",
        quantity="2",
        brand="Dawn",
        url="",
        estimated_price="4.5",
        preferred_vendor="COSTCO",
    )
    assert done.body.startswith("Done. Added 2 x “Dawn Dish soap”")
    # The shop's name matched: straight into its owner's cart, the estimate as price.
    assert deps.backend.requests == []
    [ln] = deps.backend.lines
    p = deps.backend.products[ln["product_id"]]
    assert (p["name"], p["price"], ln["quantity"]) == ("Dawn Dish soap", "4.5", 2)


async def test_failed_form_check_says_why_and_sends_it_again(deps, worker):
    forms_on(deps)
    deps.backend.add(ME, "Mia", "Member")
    deps.backend.open_cart()
    err, again = await submit(
        deps, worker, ME, "request_item", name="Soap", quantity="0"
    )
    assert "between 1 and 999" in err.body and again.flow[0] == "request_item"
    assert deps.backend.requests == []


async def test_admin_add_product_form(deps, worker):
    forms_on(deps)
    deps.backend.add(ME, perms=ADMIN_PERMS)
    deps.llm.then(calls(("open_form", {"form": "add_product"})))
    [form, *_] = await say(deps, worker, ME, "add a product")
    assert form.flow == ("add_product", {"vendors": [{"id": "1", "title": "Costco"}]})

    [done] = await submit(
        deps, worker, ME, "add_product", name="Oat milk", vendor_id="1", price="3.5"
    )
    assert done.body == "Done. Added Oat milk to the catalog."
    [p] = deps.backend.products.values()
    assert (p["name"], p["price"], p["vendor_id"]) == ("Oat milk", "3.50", 1)


async def test_member_cannot_submit_the_admin_form(deps, worker):
    forms_on(deps)
    deps.backend.add(ME, "Mia", "Member")
    [no] = await submit(
        deps, worker, ME, "add_product", name="X", vendor_id="1", price="1"
    )
    assert no.body == texts.NO_PERMISSION and deps.backend.products == {}
