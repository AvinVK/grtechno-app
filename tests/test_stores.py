"""Stock stores (kohal, 2026-12-13): "Need to create more than one stock centers - Nagpur store, Dhanbad store, Virtual local store ...
the current inventory is of nagpur store. add 2 more stores. In inventory, give filter to choose which store. Also, whenever there is
material request, stock entry or anything related to material, this field should occur. Even for material request from project side."""

import io
from decimal import Decimal

from openpyxl import load_workbook

from app.extensions import db
from app.models import DEFAULT_STORE_ID, Material, MaterialMovement, Store

from conftest import make_user, signed_in
from test_cash_purchases import worker_user
from test_inventory import add_material, add_project, add_worker

NAGPUR, DHANBAD, VIRTUAL = 1, 2, 3


def stock_in(client, mid, qty, store=None, rate=10):
    body = {"quantity": qty, "rate": rate}
    if store is not None:
        body["store_id"] = store
    res = client.post(f"/api/inventory/materials/{mid}/stock-in", json=body)
    assert res.status_code == 201, res.get_json()
    return res.get_json()["movement"]


def request_out(app, admin_client, mid, pid, qty, store=None):
    body = {"material_id": mid, "quantity": qty}
    if store is not None:
        body["store_id"] = store
    pm = signed_in(app, make_user("Priya Manager", role="project_manager"))
    res = pm.post(f"/api/projects/{pid}/material-requests", json=body)
    assert res.status_code == 201, res.get_json()
    return res.get_json()["request"]["id"]


def approve(client, movement_id, qty, **extra):
    wid = add_worker(client, f"Keeper {movement_id}")
    return client.post(f"/api/inventory/material-requests/{movement_id}/approve",
                       json={"quantity": qty, "given_by_worker_id": wid, "transport_mode": "Own vehicle", **extra})


def listing(client, **query):
    return client.get("/api/inventory/materials", query_string=query).get_json()


def row(data, mid):
    return next(m for m in data["materials"] if m["id"] == mid)


# ---------- the three stores ----------

def test_there_are_three_stores_nagpur_first(app, admin_client):
    stores = listing(admin_client)["stores"]
    assert [s["name"] for s in stores] == ["Nagpur store", "Dhanbad store", "Virtual local store"]
    assert [s["is_virtual"] for s in stores] == [False, False, True]
    assert stores[0]["id"] == DEFAULT_STORE_ID


# ---------- stock-in ----------

def test_a_stock_in_with_no_store_is_the_nagpur_one(app, admin_client):
    mid = add_material(admin_client)["id"]
    mv = stock_in(admin_client, mid, 10)
    assert mv["store_id"] == NAGPUR and mv["store_name"] == "Nagpur store"


def test_stock_is_kept_per_store_and_the_list_filters_by_store(app, admin_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 10, NAGPUR)
    stock_in(admin_client, mid, 4, DHANBAD)
    allr = row(listing(admin_client), mid)
    assert allr["stock_qty"] == 14 and allr["store_stock"] == {"1": 10.0, "2": 4.0}
    dh = listing(admin_client, store_id=DHANBAD)
    assert row(dh, mid)["stock_qty"] == 4 and row(dh, mid)["stock_value"] == 40 and dh["total_stock_value"] == 40
    assert row(dh, mid)["total_qty"] == 14
    assert row(listing(admin_client, store_id=VIRTUAL), mid)["stock_qty"] == 0
    assert listing(admin_client, store_id=NAGPUR)["total_stock_value"] == 100


def test_an_unknown_store_is_refused(app, admin_client):
    mid = add_material(admin_client)["id"]
    res = admin_client.post(f"/api/inventory/materials/{mid}/stock-in", json={"quantity": 1, "rate": 1, "store_id": 99})
    assert res.status_code == 422 and "store_id" in res.get_json()["fields"]
    assert admin_client.get("/api/inventory/materials?store_id=99").status_code == 422


def test_a_new_material_can_have_its_first_stock_go_into_a_store(app, admin_client):
    res = admin_client.post("/api/inventory/materials", json={"name": "Valves", "quantity": 5, "rate": 100, "store_id": DHANBAD})
    assert res.status_code == 201 and res.get_json()["movement"]["store_name"] == "Dhanbad store"
    mid = res.get_json()["material"]["id"]
    assert row(listing(admin_client, store_id=DHANBAD), mid)["stock_qty"] == 5


def test_editing_a_stock_in_can_move_it_to_another_store(app, admin_client):
    mid = add_material(admin_client)["id"]
    mv = stock_in(admin_client, mid, 10, NAGPUR)
    res = admin_client.patch(f"/api/inventory/materials/{mid}/movements/{mv['id']}",
                             json={"quantity": 10, "rate": 10, "entry_date": mv["entry_date"], "store_id": VIRTUAL})
    assert res.status_code == 200 and res.get_json()["movement"]["store_name"] == "Virtual local store"
    assert row(listing(admin_client, store_id=VIRTUAL), mid)["stock_qty"] == 10
    assert row(listing(admin_client, store_id=NAGPUR), mid)["stock_qty"] == 0


def test_an_edit_that_does_not_mention_the_store_keeps_it(app, admin_client):
    mid = add_material(admin_client)["id"]
    mv = stock_in(admin_client, mid, 10, DHANBAD)
    res = admin_client.patch(f"/api/inventory/materials/{mid}/movements/{mv['id']}", json={"quantity": 12, "rate": 10, "entry_date": mv["entry_date"]})
    assert res.status_code == 200 and res.get_json()["movement"]["store_id"] == DHANBAD


# ---------- material requests from a project ----------

def test_a_project_request_names_its_store_and_defaults_to_nagpur(app, admin_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 20, DHANBAD)
    pid = add_project(admin_client)
    plain = request_out(app, admin_client, mid, pid, 2)
    dh = request_out(app, admin_client, mid, pid, 3, DHANBAD)
    with app.app_context():
        assert db.session.get(MaterialMovement, plain).store_id == NAGPUR
        assert db.session.get(MaterialMovement, dh).store_id == DHANBAD
    form = admin_client.get(f"/api/projects/{pid}/material-requests").get_json()
    assert [s["name"] for s in form["stores"]] == ["Nagpur store", "Dhanbad store", "Virtual local store"]
    assert form["materials"][0]["store_stock"] == {"2": 20.0}


def test_a_request_with_a_bad_store_is_refused(app, admin_client):
    mid = add_material(admin_client)["id"]
    pid = add_project(admin_client)
    res = admin_client.post(f"/api/projects/{pid}/material-requests", json={"material_id": mid, "quantity": 1, "store_id": 42})
    assert res.status_code == 422 and "store_id" in res.get_json()["fields"]


def test_an_issue_cannot_take_more_than_its_own_store_holds(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 50, NAGPUR)
    stock_in(admin_client, mid, 4, DHANBAD)
    pid = add_project(admin_client)
    rid = request_out(app, admin_client, mid, pid, 10, DHANBAD)
    res = approve(accounts_client, rid, 10)
    assert res.status_code == 422 and "Dhanbad store" in res.get_json()["fields"]["quantity"]        # Nagpur's 50 do not cover it
    ok = approve(accounts_client, rid, 4)
    assert ok.status_code == 200
    data = listing(admin_client)
    assert row(data, mid)["store_stock"] == {"1": 50.0, "2": 0.0} and row(data, mid)["stock_qty"] == 50


def test_the_approver_can_hand_it_out_of_another_store(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 20, NAGPUR)
    pid = add_project(admin_client)
    rid = request_out(app, admin_client, mid, pid, 6, DHANBAD)                 # asked of Dhanbad, which has none
    pending = accounts_client.get("/api/inventory/material-requests").get_json()
    assert pending["requests"][0]["store_name"] == "Dhanbad store" and pending["requests"][0]["stock_qty"] == 0
    assert pending["requests"][0]["store_stock"] == {"1": 20.0}
    assert approve(accounts_client, rid, 6).status_code == 422
    res = approve(accounts_client, rid, 6, store_id=NAGPUR)
    assert res.status_code == 200 and res.get_json()["movement"]["store_name"] == "Nagpur store"
    assert row(listing(admin_client), mid)["store_stock"] == {"1": 14.0}


def test_a_shortfall_stays_pending_on_the_same_store(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 3, DHANBAD)
    pid = add_project(admin_client)
    rid = request_out(app, admin_client, mid, pid, 5, DHANBAD)
    res = approve(accounts_client, rid, 3)
    assert res.status_code == 200 and res.get_json()["remainder"]["store_id"] == DHANBAD


def test_a_return_goes_into_the_store_chosen(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 10, NAGPUR)
    pid = add_project(admin_client)
    assert approve(accounts_client, request_out(app, admin_client, mid, pid, 6, NAGPUR), 6).status_code == 200
    back = admin_client.post(f"/api/projects/{pid}/material-requests", json={"material_id": mid, "quantity": 2, "kind": "in", "store_id": DHANBAD})
    assert back.status_code == 201 and back.get_json()["request"]["store_name"] == "Dhanbad store"
    assert approve(accounts_client, back.get_json()["request"]["id"], 2).status_code == 200
    assert row(listing(admin_client), mid)["store_stock"] == {"1": 4.0, "2": 2.0}


def test_restock_is_worked_out_store_by_store(app, admin_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 50, NAGPUR)                                   # plenty - but in Nagpur
    pid = add_project(admin_client)
    request_out(app, admin_client, mid, pid, 8, DHANBAD)
    request_out(app, admin_client, mid, pid, 5, NAGPUR)
    short = admin_client.get("/api/inventory/restock").get_json()["restock"]
    assert [(r["store_name"], r["restock_qty"]) for r in short] == [("Dhanbad store", 8.0)]


def test_editing_an_entry_cannot_leave_a_store_short(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    mv = stock_in(admin_client, mid, 10, DHANBAD)
    stock_in(admin_client, mid, 10, NAGPUR)
    pid = add_project(admin_client)
    assert approve(accounts_client, request_out(app, admin_client, mid, pid, 6, DHANBAD), 6).status_code == 200
    res = admin_client.patch(f"/api/inventory/materials/{mid}/movements/{mv['id']}",
                             json={"quantity": 10, "rate": 10, "entry_date": mv["entry_date"], "store_id": NAGPUR})
    assert res.status_code == 422 and "Dhanbad store" in res.get_json()["error"]      # Dhanbad's 6 issued would have nothing behind them


def test_an_adhoc_order_checks_the_stock_of_the_store_it_asks(app, admin_client):
    from test_adhoc import _stock_item, order                 # an order that may only ask for what is in stock; 5 of its item, all Nagpur's
    pid = order(admin_client).get_json()["project_id"]
    mid = _stock_item("ABC 4 kg")
    res = admin_client.post(f"/api/projects/{pid}/material-requests", json={"material_id": mid, "quantity": 3, "store_id": DHANBAD})
    assert res.status_code == 422 and "Dhanbad store" in res.get_json()["fields"]["quantity"]
    assert admin_client.post(f"/api/projects/{pid}/material-requests", json={"material_id": mid, "quantity": 3, "store_id": NAGPUR}).status_code == 201


# ---------- purchases ----------

def test_an_approved_cash_material_purchase_is_stocked_into_its_store(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    form = who.get("/api/cash-purchases/me").get_json()
    assert [s["name"] for s in form["stores"]] == ["Nagpur store", "Dhanbad store", "Virtual local store"]
    res = who.post("/api/cash-purchases/me", json={"category": "material", "material_name": "Cement", "quantity": "10", "unit": "bags",
                                                   "amount": "400", "store_id": VIRTUAL})
    entry = res.get_json()["entry"]
    assert res.status_code == 201 and entry["store_name"] == "Virtual local store"
    admin_client.post(f"/api/cash-purchases/{entry['id']}/approve")
    with app.app_context():
        assert MaterialMovement.query.one().store_id == VIRTUAL


def test_a_cash_purchase_with_no_store_goes_to_nagpur_and_other_expenses_have_none(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    plain = who.post("/api/cash-purchases/me", json={"category": "material", "material_name": "Cement", "quantity": "1", "unit": "bag", "amount": "80"}).get_json()["entry"]
    other = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Toll", "amount": "100", "store_id": DHANBAD}).get_json()["entry"]
    assert plain["store_id"] == NAGPUR and other["store_id"] is None
    admin_client.post(f"/api/cash-purchases/{plain['id']}/approve")
    with app.app_context():
        assert MaterialMovement.query.one().store_id == NAGPUR


def test_an_admin_material_purchase_is_stocked_into_the_store_picked(app, admin_client):
    form = admin_client.get("/api/admin-purchases").get_json()
    assert len(form["stores"]) == 3
    res = admin_client.post("/api/admin-purchases", json={"category": "material", "material_name": "Pipes", "quantity": "10", "unit": "mtr",
                                                          "amount": "1000", "payment_account": "GR BB", "store_id": DHANBAD})
    assert res.status_code == 201 and res.get_json()["entry"]["store_name"] == "Dhanbad store"
    with app.app_context():
        material = Material.query.filter_by(name="Pipes").one()
        assert MaterialMovement.query.one().store_id == DHANBAD
    assert row(listing(admin_client, store_id=DHANBAD), material.id)["stock_qty"] == 10


# ---------- the report ----------

def test_the_inventory_report_can_be_narrowed_to_one_store(app, admin_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 10, NAGPUR)
    stock_in(admin_client, mid, 4, DHANBAD, rate=20)
    allr = admin_client.get("/api/inventory/report", query_string={"part": "in"}).get_json()
    assert allr["report"]["count"] == 2 and {e["store"] for e in allr["report"]["entries"]} == {"Nagpur store", "Dhanbad store"}
    assert len(allr["stores"]) == 3
    dh = admin_client.get("/api/inventory/report", query_string={"part": "in", "store_id": DHANBAD}).get_json()
    assert dh["report"]["count"] == 1 and dh["report"]["entries"][0]["quantity"] == 4
    status = admin_client.get("/api/inventory/report", query_string={"part": "status", "store_id": DHANBAD}).get_json()["report"]
    assert status["rows"][0]["quantity"] == 4 and status["rows"][0]["rate"] == 20 and status["total"] == 80
    assert admin_client.get("/api/inventory/report", query_string={"store_id": 77}).status_code == 422


def test_the_excel_report_has_a_store_column_and_follows_the_filter(app, admin_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 10, NAGPUR)
    stock_in(admin_client, mid, 4, DHANBAD)
    res = admin_client.get("/api/reports/inventory", query_string={"store_id": DHANBAD})
    wb = load_workbook(io.BytesIO(res.data))
    header = [c.value for c in wb["Stock in"][1]]
    assert header[1] == "Store"
    body = [[c.value for c in r] for r in wb["Stock in"].iter_rows(min_row=2)]
    assert [r[1] for r in body if r[0] != "Total"] == ["Dhanbad store"]


# ---------- older entries ----------

def test_a_stock_entry_that_never_named_a_store_is_nagpurs(app, admin_client):
    """Everything in Inventory before stores existed was the Nagpur store's (kohal, 2026-12-13) - and the migration gives older rows that by default."""
    with app.app_context():
        m = Material(name="Old stock", stock_qty=Decimal("0"), avg_rate=Decimal("0"))
        db.session.add(m)
        db.session.flush()
        mv = MaterialMovement(material=m, kind="in", quantity=Decimal("7"), rate=Decimal("5"), amount=Decimal("35"),
                              entry_date=__import__("datetime").date(2026, 10, 1))
        db.session.add(mv)
        db.session.commit()
        assert mv.store_id == DEFAULT_STORE_ID and db.session.get(Store, mv.store_id).name == "Nagpur store"


# ---------- each store keeps its own cost ----------

def test_each_store_has_its_own_average_cost_and_issues_draw_down_at_it(app, admin_client, accounts_client):
    mid = add_material(admin_client)["id"]
    stock_in(admin_client, mid, 20, NAGPUR, rate=100)
    stock_in(admin_client, mid, 6, DHANBAD, rate=110)
    dh = listing(admin_client, store_id=DHANBAD)
    assert row(dh, mid)["stock_value"] == 660 and dh["total_stock_value"] == 660          # bought at 110 each, not the blended 102
    whole = row(listing(admin_client), mid)
    assert whole["stock_qty"] == 26 and whole["stock_value"] == 2660 and whole["avg_rate"] == 102.31      # (20*100 + 6*110) / 26
    pid = add_project(admin_client)
    out = approve(accounts_client, request_out(app, admin_client, mid, pid, 4, DHANBAD), 4).get_json()["movement"]
    assert out["rate"] == 110 and out["amount"] == 440                                    # drawn down at Dhanbad's own cost
    assert row(listing(admin_client, store_id=DHANBAD), mid)["stock_value"] == 220
    status = admin_client.get("/api/inventory/report", query_string={"part": "status"}).get_json()["report"]
    assert status["rows"][0]["quantity"] == 22 and status["total"] == 2000 + 220
