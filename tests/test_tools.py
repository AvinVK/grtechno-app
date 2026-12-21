"""Tools and equipment (kohal, 2026-12-17): counted by quantity, a project manager's entries wait for the admin and change nothing until
approved, a manager's purchase comes out of their own cash (never a bank account), the admin's names one and shows in Accounts."""

from datetime import date

from app.extensions import db
from app.models import Worker
from app.timeutil import today_local
from test_expense_approval import _cash
from test_fooding import daily_wage_worker

TODAY = lambda: today_local().isoformat()


def _mistri(name="Raju Mistri"):
    return daily_wage_worker(name, fooding_opt_in=False)


def _buy(client, name="Drill machine", qty="5", rate="2000", **over):
    body = {"name": name, "description": "Hammer drill", "qty": qty, "rate": rate, "supplier": "Hardware Hub", "entry_date": TODAY(),
            "remark": "", **over}
    return client.post("/api/tools/purchases", json=body)


def _stock(client):
    return {t["name"]: t for t in client.get("/api/tools").get_json()["tools"]}


def _entry(client, kind, tool_id, qty, **over):
    body = {"tool_id": tool_id, "qty": qty, "entry_date": TODAY(), **over}
    return client.post(f"/api/tools/{kind}", json=body)


def test_the_admins_purchase_counts_at_once_and_is_a_debit_in_accounts(admin_client):
    res = _buy(admin_client, payment_account="GR BB")
    assert res.status_code == 201, res.get_json()
    assert res.get_json()["entry"]["status"] == "approved" and res.get_json()["entry"]["amount"] == 10000
    drill = _stock(admin_client)["Drill machine"]
    assert (drill["in_store"], drill["total"], drill["description"]) == (5, 5, "Hammer drill")
    debits = [e for e in admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"] if e["reason"] == "Tools & equipment"]
    assert [(d["amount"], d["party"]) for d in debits] == [(10000.0, "Hardware Hub")]
    # the supplier was added to the list for next time
    assert "Hardware Hub" in admin_client.get("/api/tools").get_json()["suppliers"]


def test_the_admin_must_name_an_account_and_a_manager_never_may(admin_client, manager_client, manager, admin):
    assert _buy(admin_client).status_code == 422
    _cash(admin_client, manager)
    res = _buy(manager_client, payment_account="GR BB")
    assert res.status_code == 422 and "payment_account" in res.get_json()["fields"]
    assert _stock(admin_client) == {}              # a refused purchase leaves no half-made tool behind


def test_a_managers_purchase_waits_then_comes_off_their_cash(admin_client, manager_client, manager):
    wid = _cash(admin_client, manager, "20000")
    res = _buy(manager_client)
    assert res.status_code == 201 and res.get_json()["entry"]["status"] == "pending"
    assert _stock(admin_client)["Drill machine"]["in_store"] == 0
    assert admin_client.get(f"/api/cash-purchases/{wid}").get_json()["account"]["remaining"] == 20000

    entry_id = res.get_json()["entry"]["id"]
    assert manager_client.post(f"/api/tools/entries/{entry_id}/approve").status_code == 403      # only the admin decides
    assert admin_client.post(f"/api/tools/entries/{entry_id}/approve").status_code == 200
    assert _stock(admin_client)["Drill machine"]["in_store"] == 5
    detail = admin_client.get(f"/api/cash-purchases/{wid}").get_json()
    assert detail["account"]["remaining"] == 10000
    assert any(p["material_name"] == "Tool · Drill machine" and p["status"] == "approved" for p in detail["entries"])
    assert admin_client.post(f"/api/tools/entries/{entry_id}/approve").status_code == 409       # not twice
    # nothing for Accounts: the money left a bank account when the cash was given
    assert not [e for e in admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"] if e["reason"] == "Tools & equipment"]


def test_a_manager_with_no_cash_or_too_little_is_told(admin_client, manager_client, manager):
    res = _buy(manager_client)
    assert res.status_code == 422 and "No cash" in res.get_json()["fields"]["rate"]
    _cash(admin_client, manager, "500")
    assert _buy(manager_client).status_code == 422                       # 10,000 is more than 500


def test_a_rejected_entry_changes_nothing(admin_client, manager_client, manager):
    wid = _cash(admin_client, manager, "20000")
    entry_id = _buy(manager_client).get_json()["entry"]["id"]
    assert admin_client.post(f"/api/tools/entries/{entry_id}/reject").status_code == 200
    assert _stock(admin_client)["Drill machine"]["in_store"] == 0
    assert admin_client.get(f"/api/cash-purchases/{wid}").get_json()["account"]["remaining"] == 20000
    assert admin_client.post(f"/api/tools/entries/{entry_id}/approve").status_code == 409


def test_assign_remove_and_move_count_by_quantity(admin_client):
    _buy(admin_client, payment_account="GR BB")
    raju, sunil = _mistri("Raju Mistri"), _mistri("Sunil Mistri")
    tool = _stock(admin_client)["Drill machine"]["id"]

    r = _entry(admin_client, "assignments", tool, 2, to_worker_id=raju); assert r.status_code == 201, r.get_json()
    assert _entry(admin_client, "assignments", tool, 4, to_worker_id=sunil).status_code == 422      # 3 left in the store
    drill = _stock(admin_client)["Drill machine"]
    assert (drill["in_store"], drill["with_mistris"], drill["under_repair"], drill["total"]) == (3, 2, 0, 5)

    assert _entry(admin_client, "movements", tool, 1, from_worker_id=raju, to_worker_id=sunil, purpose="Site shifted").status_code == 201
    assert _entry(admin_client, "movements", tool, 1, from_worker_id=raju, to_worker_id=raju, purpose="x").status_code == 422
    assert _entry(admin_client, "movements", tool, 5, from_worker_id=raju, to_worker_id=sunil, purpose="x").status_code == 422     # he has 1
    assert _entry(admin_client, "removals", tool, 1, from_worker_id=sunil).status_code == 422                                       # purpose needed
    assert _entry(admin_client, "removals", tool, 1, from_worker_id=sunil, purpose="Motor burnt").status_code == 201
    drill = _stock(admin_client)["Drill machine"]
    assert (drill["in_store"], drill["with_mistris"], drill["under_repair"], drill["total"]) == (3, 1, 1, 5)
    assert [(h["name"], h["qty"]) for h in drill["holders"]] == [("Raju Mistri", 1)]

    people = admin_client.get("/api/tools/by-mistri").get_json()["mistris"]
    assert [(m["name"], m["total"], [(i["tool_name"], i["qty"]) for i in m["items"]]) for m in people] == [("Raju Mistri", 1, [("Drill machine", 1)])]


def test_the_stock_says_when_each_mistri_was_given_the_tool(admin_client):
    _buy(admin_client, payment_account="GR BB")
    raju, sunil = _mistri("Raju Mistri"), _mistri("Sunil Mistri")
    tool = _stock(admin_client)["Drill machine"]["id"]
    assert _entry(admin_client, "assignments", tool, 2, to_worker_id=raju, entry_date="2026-12-10").status_code == 201
    assert _stock(admin_client)["Drill machine"]["holders"][0]["since"] == "2026-12-10"
    assert _stock(admin_client)["Drill machine"]["holders"][0]["hand_overs"] == 1
    # a second hand-over to the same mistri, and one moved over to another: each shows its latest date and how many hand-overs
    assert _entry(admin_client, "assignments", tool, 1, to_worker_id=raju, entry_date="2026-12-15").status_code == 201
    assert _entry(admin_client, "movements", tool, 1, from_worker_id=raju, to_worker_id=sunil, purpose="Site shifted", entry_date="2026-12-18").status_code == 201
    holders = {h["name"]: (h["qty"], h["since"], h["hand_overs"]) for h in _stock(admin_client)["Drill machine"]["holders"]}
    assert holders == {"Raju Mistri": (2, "2026-12-15", 2), "Sunil Mistri": (1, "2026-12-18", 1)}


def test_only_daily_wage_employees_are_mistris(admin_client):
    _buy(admin_client, payment_account="GR BB")
    salaried = Worker(name="Salaried Sam", category="manpower", employment_type="regular")
    db.session.add(salaried)
    db.session.commit()
    tool = _stock(admin_client)["Drill machine"]["id"]
    assert _entry(admin_client, "assignments", tool, 1, to_worker_id=salaried.id).status_code == 422
    names = [m["name"] for m in admin_client.get("/api/tools").get_json()["mistris"]]
    assert "Salaried Sam" not in names


def test_a_managers_assignment_waits_and_is_checked_again_when_approved(admin_client, manager_client):
    _buy(admin_client, qty="3", payment_account="GR BB")
    raju = _mistri()
    tool = _stock(admin_client)["Drill machine"]["id"]
    first = _entry(manager_client, "assignments", tool, 3, to_worker_id=raju).get_json()["entry"]
    second = _entry(manager_client, "assignments", tool, 3, to_worker_id=raju).get_json()["entry"]
    assert _stock(admin_client)["Drill machine"]["in_store"] == 3                # both only waiting
    assert admin_client.post(f"/api/tools/entries/{first['id']}/approve").status_code == 200
    res = admin_client.post(f"/api/tools/entries/{second['id']}/approve")
    assert res.status_code == 409 and "no Drill machine in the store" in res.get_json()["error"]
    assert _stock(admin_client)["Drill machine"]["with_mistris"] == 3


def test_access_follows_the_module(client, admin_client, manager_client, accounts_client):
    assert manager_client.get("/api/tools").status_code == 200
    assert manager_client.get("/tools").status_code == 200
    assert accounts_client.get("/api/tools").status_code == 403                  # not given to the accountant
    assert client.get("/api/tools").status_code == 403
    assert admin_client.get("/api/tools").get_json()["waiting"] == 0
    assert manager_client.get("/api/tools").get_json()["is_admin"] is False
    assert manager_client.get("/api/tools").get_json()["payment_accounts"] == []   # a manager never sees the bank accounts


def test_the_future_and_bad_numbers_are_refused(admin_client):
    assert _buy(admin_client, qty="0", payment_account="GR BB").status_code == 422
    assert _buy(admin_client, qty="1.5", payment_account="GR BB").status_code == 422
    assert _buy(admin_client, rate="-3", payment_account="GR BB").status_code == 422
    assert _buy(admin_client, entry_date="2999-01-01", payment_account="GR BB").status_code == 422
    assert _buy(admin_client, name="", payment_account="GR BB").status_code == 422
    assert _stock(admin_client) == {}


def test_adding_to_stock_needs_no_payment_and_a_managers_waits(admin_client, manager_client):
    res = admin_client.post("/api/tools/stock", json={"name": "Spanner set", "description": "12 piece", "qty": "4"})
    assert res.status_code == 201, res.get_json()
    entry = res.get_json()["entry"]
    assert entry["status"] == "approved" and entry["kind"] == "stock" and entry["entry_date"] == TODAY() and entry["amount"] is None
    assert _stock(admin_client)["Spanner set"]["in_store"] == 4
    # no bank debit, no cash taken - and a rate is optional
    assert not [e for e in admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"] if e["reason"] == "Tools & equipment"]
    waiting = manager_client.post("/api/tools/stock", json={"name": "Spanner set", "qty": "2", "rate": "150"})
    assert waiting.status_code == 201 and waiting.get_json()["entry"]["status"] == "pending" and waiting.get_json()["entry"]["rate"] == 150
    assert _stock(admin_client)["Spanner set"]["in_store"] == 4          # waits for the admin
    assert admin_client.post(f"/api/tools/entries/{waiting.get_json()['entry']['id']}/approve").status_code == 200
    assert _stock(admin_client)["Spanner set"]["in_store"] == 6
    assert admin_client.post("/api/tools/stock", json={"name": "Spanner set", "qty": "0"}).status_code == 422
    assert admin_client.post("/api/tools/stock", json={"name": "Spanner set", "qty": "1", "rate": "-5"}).status_code == 422


def test_tools_sit_inside_inventory_not_as_a_tile(admin_client, manager_client, accounts_client):
    # no tile on the Me hub or in the menu list ...
    assert "Tools & equipment" not in [m["name"] for m in manager_client.get("/api/modules").get_json()["modules"]]
    assert "Tools &amp; equipment" not in manager_client.get("/me").get_data(as_text=True)
    # ... but the Materials | Tools switch is on both pages for someone who has both, and Inventory stays the current tab
    for who in (admin_client, manager_client):
        for url in ("/inventory", "/tools"):
            html = who.get(url).get_data(as_text=True)
            assert 'class="seg-switch"' in html and 'href="/tools"' in html and 'href="/inventory"' in html
    assert 'aria-current="page"' in manager_client.get("/tools").get_data(as_text=True)
    # the accountant has neither tools nor ... the switch
    assert 'class="seg-switch"' not in accounts_client.get("/inventory").get_data(as_text=True)


def test_a_tools_name_and_description_can_be_edited_without_touching_counts(admin_client, manager_client, accounts_client):
    _buy(admin_client, payment_account="GR BB")
    _buy(admin_client, name="Hacksaw", qty="2", payment_account="GR BB")
    tool = _stock(admin_client)["Drill machine"]["id"]
    for who in (admin_client, manager_client):
        res = who.patch(f"/api/tools/{tool}", json={"name": "Drill machine 13mm", "description": "Bosch"})
        assert res.status_code == 200 and res.get_json()["tool"]["name"] == "Drill machine 13mm"
        res = who.patch(f"/api/tools/{tool}", json={"name": "Drill machine", "description": "Hammer drill"})
        assert res.status_code == 200
    drill = _stock(admin_client)["Drill machine"]
    assert (drill["in_store"], drill["description"]) == (5, "Hammer drill")
    assert admin_client.patch(f"/api/tools/{tool}", json={"name": "hacksaw"}).status_code == 422       # another tool has that name
    assert admin_client.patch(f"/api/tools/{tool}", json={"name": "  "}).status_code == 422
    assert admin_client.patch("/api/tools/9999", json={"name": "x"}).status_code == 404
    assert accounts_client.patch(f"/api/tools/{tool}", json={"name": "x"}).status_code == 403            # no tools access
    entries = admin_client.get("/api/tools/entries").get_json()["entries"]
    assert {e["tool_name"] for e in entries} == {"Drill machine", "Hacksaw"}


def test_a_tool_bought_from_log_purchase_lists_there_while_it_waits_and_once_after(admin_client, manager_client, accounts_client, manager):
    wid = _cash(admin_client, manager, "20000")
    _buy(admin_client, payment_account="GR BB")                                   # Drill machine is already a tool
    # Tools & equipment is a category for whoever may buy tools, with the tools already on the list to pick from
    mine = manager_client.get("/api/cash-purchases/me").get_json()
    assert [t["name"] for t in mine["tools"]] == ["Drill machine"]
    assert accounts_client.get("/api/cash-purchases/me").status_code in (200, 404)

    entry_id = _buy(manager_client, qty="2", rate="500").get_json()["entry"]["id"]
    waiting = manager_client.get("/api/cash-purchases/me").get_json()["entries"]
    assert [(e["kind"], e["status"], e["material_name"], e["amount"]) for e in waiting if e.get("kind") == "tool"] == [("tool", "pending", "Tool · Drill machine", 1000)]

    assert admin_client.post(f"/api/tools/entries/{entry_id}/approve").status_code == 200
    done = manager_client.get("/api/cash-purchases/me").get_json()["entries"]
    assert [e["status"] for e in done if e["material_name"] == "Tool · Drill machine"] == ["approved"]      # once, not twice
    assert not [e for e in done if e.get("kind") == "tool"]
    assert admin_client.get(f"/api/cash-purchases/{wid}").get_json()["account"]["remaining"] == 19000

    rejected = _buy(manager_client, qty="1", rate="100").get_json()["entry"]["id"]
    assert admin_client.post(f"/api/tools/entries/{rejected}/reject").status_code == 200
    shown = [e for e in manager_client.get("/api/cash-purchases/me").get_json()["entries"] if e.get("kind") == "tool"]
    assert [e["status"] for e in shown] == ["rejected"]


def test_log_purchase_offers_tools_only_to_someone_who_may_buy_them(accounts_client):
    res = accounts_client.get("/api/cash-purchases/me")
    if res.status_code == 200:
        assert res.get_json()["tools"] is None


def test_a_typed_tool_name_is_checked_against_the_tools_already_there(admin_client, manager_client):
    _buy(admin_client, name="Angle grinder", payment_account="GR BB")
    _buy(admin_client, name="Drill 25mm bit", payment_account="GR BB")
    raju = _mistri()
    grinder = _stock(admin_client)["Angle grinder"]["id"]
    assert _entry(admin_client, "assignments", grinder, 2, to_worker_id=raju).status_code == 201

    def similar(name, client=admin_client):
        res = client.get("/api/tools/similar", query_string={"name": name})
        assert res.status_code == 200
        return [(m["name"], m["stock_qty"]) for m in res.get_json()["matches"]]

    assert similar("Angel grinder") == [("Angle grinder", 5)]                 # a slip of the pen - counted wherever the five are (3 in store, 2 out)
    assert similar("grinder angle") == [("Angle grinder", 5)]                 # the words the other way round
    assert similar("Anglegrinder") == [("Angle grinder", 5)]                  # spacing
    assert similar("Drill 50mm bit") == []                                    # a different size is a different tool
    assert similar("Hammer") == [] and similar("an") == [] and similar("") == []
    assert similar("Angel grinder", manager_client) == [("Angle grinder", 5)]    # whoever may use the Tools page


def test_the_tools_report_shows_where_every_tool_stood_at_the_month_end_and_what_happened_in_it(admin_client, manager_client, manager):
    import io

    import pytest
    openpyxl = pytest.importorskip("openpyxl")
    _buy(admin_client, name="Drill machine", qty="5", rate="2000", payment_account="GR BB", entry_date="2026-11-10")            # 10,000
    _buy(admin_client, name="Angle grinder", qty="2", rate="1500", payment_account="GR BB", entry_date="2026-12-02")            # 3,000
    raju, sunil = _mistri("Raju Mistri"), _mistri("Sunil Mistri")
    drill = _stock(admin_client)["Drill machine"]["id"]
    assert _entry(admin_client, "assignments", drill, 2, to_worker_id=raju, entry_date="2026-11-15").status_code == 201
    assert _entry(admin_client, "movements", drill, 1, from_worker_id=raju, to_worker_id=sunil, purpose="Site shifted", entry_date="2026-12-05").status_code == 201
    assert _entry(admin_client, "removals", drill, 1, from_worker_id=raju, purpose="Motor burnt", entry_date="2026-12-09").status_code == 201
    assert _entry(manager_client, "assignments", drill, 1, to_worker_id=sunil, entry_date="2026-12-10").status_code == 201            # waits: not counted
    stocked = admin_client.post("/api/tools/stock", json={"name": "Hammer", "qty": 4, "entry_date": "2026-12-03", "description": ""})
    assert stocked.status_code == 201, stocked.get_json()

    def book(month):
        res = admin_client.get("/api/reports/tools", query_string={"month": month})
        assert res.status_code == 200, res.data
        wb = openpyxl.load_workbook(io.BytesIO(res.data), data_only=True)
        return wb, {name: [list(r) for r in wb[name].iter_rows(values_only=True)] for name in wb.sheetnames}

    wb, sheets = book("2026-12")
    assert wb.sheetnames == ["Summary", "Purchases", "Stock additions", "Movements", "With mistris"]
    table = {r[0]: r[2:] for r in sheets["Summary"] if r[0] in ("Drill machine", "Angle grinder", "Hammer", "Total")}
    # in store, with mistris, under repair, total, bought in month, added in month, spent in month
    assert table["Drill machine"] == [3, 1, 1, 5, 0, 0, 0.0]                  # 5 bought, 2 given out, 1 moved (still out), 1 to repair
    assert table["Angle grinder"] == [2, 0, 0, 2, 2, 0, 3000.0]
    assert table["Hammer"] == [4, 0, 0, 4, 0, 4, 0.0]
    assert table["Total"][:4] == [9, 1, 1, 11]
    assert [(r[1], r[2], r[4], r[6]) for r in sheets["Purchases"][1:]] == [("Angle grinder", 2, 3000.0, "GR BB")]               # December only
    assert [(r[1], r[2]) for r in sheets["Stock additions"][1:]] == [("Hammer", 4)]
    assert [(r[1], r[2], r[3], r[4], r[5]) for r in sheets["Movements"][1:]] == [
        ("Drill machine", "Moved between mistris", 1, "Raju Mistri", "Sunil Mistri"),
        ("Drill machine", "Taken back (damaged / for repair)", 1, "Raju Mistri", None)]                                    # the waiting one is not here
    assert [(r[0], r[1], r[2], r[3].date()) for r in sheets["With mistris"][1:]] == [("Sunil Mistri", "Drill machine", 1, date(2026, 12, 5))]

    _, november = book("2026-11")                                     # as at the end of November: only the drill, 2 of them out with Raju
    nov = {r[0]: r[2:6] for r in november["Summary"] if r[0] in ("Drill machine", "Angle grinder", "Hammer")}
    assert nov == {"Drill machine": [3, 2, 0, 5]}
    assert admin_client.get("/api/reports/tools/view", query_string={"month": "2026-12"}).status_code == 200
    assert manager_client.get("/api/reports/tools").status_code == 403
