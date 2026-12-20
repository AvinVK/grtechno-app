"""Cash purchases (kohal, 2026-10-21): money an admin/accountant hands an employee, tracked through to what
they actually bought with it and whether that's been approved yet - see app/cash_purchases.py and
models.CashAccount/CashTopup/CashPurchase."""

from decimal import Decimal

from app.extensions import db
from app.models import CashAccount, Worker
from conftest import make_user, signed_in


def add_worker(name="Deepak Daily", role="project_manager"):
    """A worker the admin may give cash to: signed up as a project manager (kohal, 2026-11-05: only project managers and
    accountants can be given cash). Pass role="helper" (or similar) for one who may not."""
    user = make_user(name, role=role)
    worker = Worker(name=name, category="manpower", employment_type="contractor", user_code=user.code)
    db.session.add(worker)
    db.session.commit()
    return worker.id


def worker_user(app, name="Deepak Daily", pin="285193", employment_type="contractor", role="project_manager"):
    """A signed-in User with a matching Worker, linked the way sync_worker_for_user would. Defaults to
    contractor, not daily_wages, despite the name - most tests here are about the cash-purchase feature
    itself, not employment type, and a daily-wage worker can't request cash at all any more (kohal,
    2026-10-21: "daily wages employee should not be able to request for cash" - see
    test_a_daily_wage_worker_cannot_request_cash, which overrides this specifically to prove that ban)."""
    user = make_user(name, pin=pin, role=role)
    worker = Worker(name=name, category="manpower", employment_type=employment_type, user_code=user.code)
    db.session.add(worker)
    db.session.commit()
    return signed_in(app, user), worker.id


# ---------- admin/accountant: giving cash ----------

def test_only_admin_or_accountant_can_see_pending_but_only_the_admin_can_give(client, accounts_client, admin_client):
    """kohal, 2026-11-02: only the admin hands cash over - it is paid out through the bank accounts."""
    wid = add_worker()
    assert client.post(f"/api/cash-purchases/{wid}/give", json={"amount": 100, "payment_mode": "CASH"}).status_code == 403
    assert client.get("/api/cash-purchases/pending").status_code == 403
    assert accounts_client.get("/api/cash-purchases/pending").status_code == 200           # can look ...
    assert accounts_client.get("/api/cash-purchases/pending").get_json()["can_decide"] is False
    assert accounts_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": 100, "payment_mode": "CASH"}).status_code == 403
    assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": 100, "payment_mode": "CASH"}).status_code == 200
    assert admin_client.get("/api/cash-purchases/pending").get_json()["can_decide"] is True


def test_giving_cash_creates_the_account(admin_client):
    wid = add_worker()
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    assert res.status_code == 200
    body = res.get_json()["account"]
    assert body["given_total"] == 2000.0 and body["spent_total"] == 0.0 and body["remaining"] == 2000.0


def test_a_second_give_adds_to_the_balance_not_replaces_it(admin_client):
    wid = add_worker()
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500", "payment_mode": "CASH"})
    assert res.get_json()["account"]["given_total"] == 2500.0


def test_give_amount_must_be_a_positive_number(admin_client):
    wid = add_worker()
    for bad in ("0", "-5", "abc", ""):
        res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": bad, "payment_mode": "CASH"})
        assert res.status_code == 422 and "amount" in res.get_json()["fields"], bad


def test_give_requires_a_valid_payment_mode(admin_client):
    wid = add_worker()
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500"})
    assert res.status_code == 422 and "payment_mode" in res.get_json()["fields"]
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500", "payment_mode": "Cheque"})
    assert res.status_code == 422 and "payment_mode" in res.get_json()["fields"]


def test_giving_cash_to_an_unknown_worker_is_a_404(admin_client):
    res = admin_client.post("/api/cash-purchases/999999/give", json={"amount": "500", "payment_mode": "CASH"})
    assert res.status_code == 404


def test_a_project_manager_or_accountant_can_receive_cash_no_opt_in_needed(admin_client):
    """Unlike fooding, there's no eligibility checkbox - a project manager or accountant (salaried or not) can be given cash."""
    salaried = Worker(name="Sanjay Salary", category="staff", employment_type="regular", user_code=make_user("Sanjay Salary", role="accounts").code)
    db.session.add(salaried)
    db.session.commit()
    res = admin_client.post(f"/api/cash-purchases/{salaried.id}/give", json={"amount": "300", "payment_mode": "CASH"})
    assert res.status_code == 200


# ---------- the employee's own view ----------

def test_cash_purchases_me_needs_a_worker_row(client):
    assert client.get("/api/cash-purchases/me").status_code == 404
    assert client.post("/api/cash-purchases/me", json={}).status_code == 404


def test_a_worker_with_nothing_given_yet_sees_no_account_not_an_error(app):
    who, wid = worker_user(app)
    data = who.get("/api/cash-purchases/me").get_json()
    assert data["account"] is None and data["entries"] == []


def test_a_worker_sees_their_own_account_once_given_cash(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "1500", "payment_mode": "CASH"})
    data = who.get("/api/cash-purchases/me").get_json()
    assert data["account"]["given_total"] == 1500.0 and data["account"]["remaining"] == 1500.0


# ---------- logging a purchase ----------

def test_logging_a_purchase_needs_cash_given_first(app):
    who, wid = worker_user(app)
    res = who.post("/api/cash-purchases/me", json={
        "category": "other", "material_name": "Diesel", "amount": "500", "entry_date": "2026-10-21",
    })
    assert res.status_code == 422


def test_logging_a_purchase_creates_a_pending_entry(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={
        "category": "other", "entry_date": "2026-10-21", "material_name": "Diesel", "quantity": "10", "unit": "litres",
        "amount": "900", "supplier": "Highway Fuels", "note": "For the site generator",
    })
    assert res.status_code == 201
    entry = res.get_json()["entry"]
    assert entry["status"] == "pending" and entry["material_name"] == "Diesel"
    assert entry["quantity"] == 10.0 and entry["unit"] == "litres" and entry["amount"] == 900.0
    assert entry["supplier"] == "Highway Fuels" and entry["worker_name"] == "Deepak Daily"

    # not yet counted against the balance - only an approval does that
    account = who.get("/api/cash-purchases/me").get_json()["account"]
    assert account["spent_total"] == 0.0 and account["remaining"] == 2000.0


def test_purchase_needs_material_name_and_a_positive_amount(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"material_name": "", "amount": "500"})
    assert res.status_code == 422 and "material_name" in res.get_json()["fields"]
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "0"})
    assert res.status_code == 422 and "amount" in res.get_json()["fields"]
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel"})
    assert res.status_code == 422 and "amount" in res.get_json()["fields"]


def test_purchase_quantity_is_optional_but_must_be_positive_if_given(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Toll receipt", "amount": "80"})
    assert res.status_code == 201 and res.get_json()["entry"]["quantity"] is None

    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "80", "quantity": "0"})
    assert res.status_code == 422 and "quantity" in res.get_json()["fields"]


def test_a_purchase_defaults_to_todays_date(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "80"})
    assert res.get_json()["entry"]["entry_date"]   # some ISO date, not blank


# ---------- approving / rejecting ----------

def test_approving_a_purchase_deducts_the_balance(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]

    res = admin_client.post(f"/api/cash-purchases/{entry_id}/approve")
    assert res.status_code == 200
    entry = res.get_json()["entry"]
    assert entry["status"] == "approved" and entry["approved_by_name"] == "grtechno"

    account = who.get("/api/cash-purchases/me").get_json()["account"]
    assert account["spent_total"] == 900.0 and account["remaining"] == 1100.0


def test_spending_more_than_given_leaves_remaining_negative(app, admin_client):
    """No stock-style ceiling here - cash can be overspent, the employee is just owed the difference back."""
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "700"}).get_json()["entry"]["id"]
    admin_client.post(f"/api/cash-purchases/{entry_id}/approve")
    account = who.get("/api/cash-purchases/me").get_json()["account"]
    assert account["remaining"] == -200.0


def test_rejecting_a_purchase_leaves_the_balance_untouched(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]

    res = admin_client.post(f"/api/cash-purchases/{entry_id}/reject")
    assert res.status_code == 200 and res.get_json()["entry"]["status"] == "rejected"
    account = who.get("/api/cash-purchases/me").get_json()["account"]
    assert account["spent_total"] == 0.0 and account["remaining"] == 2000.0


def test_cannot_approve_or_reject_twice(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]
    admin_client.post(f"/api/cash-purchases/{entry_id}/approve")
    assert admin_client.post(f"/api/cash-purchases/{entry_id}/approve").status_code == 409
    assert admin_client.post(f"/api/cash-purchases/{entry_id}/reject").status_code == 409


def test_an_accountant_cannot_approve_or_reject_a_purchase_only_the_admin_can(app, admin_client):
    """kohal, 2026-11-02: "only admin can approve it since only admin can open the phonepe app and pay through the
    bank accounts" - an accountant (who may also have a Worker row, and log purchases) can look but not decide."""
    accountant = make_user("Anil Accounts", role="accounts")
    requester = signed_in(app, accountant)
    with app.app_context():
        w = Worker(name="Anil Accounts", category="staff", employment_type="daily_wages", user_code=accountant.code)
        db.session.add(w)
        db.session.commit()
        wid = w.id
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = requester.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]

    assert requester.post(f"/api/cash-purchases/{entry_id}/approve").status_code == 403
    assert requester.post(f"/api/cash-purchases/{entry_id}/reject").status_code == 403
    other = signed_in(app, make_user("Other Accounts", role="accounts"))
    assert other.post(f"/api/cash-purchases/{entry_id}/approve").status_code == 403
    assert admin_client.post(f"/api/cash-purchases/{entry_id}/approve").status_code == 200


def test_an_accountant_cannot_decide_a_cash_request_either(app, admin_client, accounts_client):
    who, wid = worker_user(app)
    rid = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]["id"]
    assert accounts_client.get("/api/cash-purchases/requests").get_json()["can_decide"] is False
    assert accounts_client.post(f"/api/cash-purchases/requests/{rid}/reject").status_code == 403
    assert accounts_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH", "request_id": rid}).status_code == 403
    assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH", "request_id": rid}).status_code == 200


def test_pending_list_only_shows_pending_entries(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    e1 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]
    e2 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Cement", "amount": "400"}).get_json()["entry"]["id"]
    admin_client.post(f"/api/cash-purchases/{e1}/approve")

    ids = [p["id"] for p in admin_client.get("/api/cash-purchases/pending").get_json()["pending"]]
    assert e2 in ids and e1 not in ids


def test_pending_response_includes_workers_and_payment_modes_for_the_give_sheet(admin_client):
    add_worker("Ramesh Welder")
    data = admin_client.get("/api/cash-purchases/pending").get_json()
    assert any(w["name"] == "Ramesh Welder" for w in data["workers"])
    assert data["payment_modes"] == ["VK PP BB", "GR CANARA BANK", "VK GPAY SBI", "GR BB", "CASH", "GR BOB", "GR YES BANK", "CASH DHANBAD", "CASH IN HAND DHANBAD", "YES BANK", "GR BB DHANBAD NEW"]


def test_mes_entries_show_every_status_newest_first(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    e1 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]
    e2 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Cement", "amount": "400"}).get_json()["entry"]["id"]
    admin_client.post(f"/api/cash-purchases/{e1}/approve")
    admin_client.post(f"/api/cash-purchases/{e2}/reject")

    entries = who.get("/api/cash-purchases/me").get_json()["entries"]
    statuses = {e["id"]: e["status"] for e in entries}
    assert statuses[e1] == "approved" and statuses[e2] == "rejected"


# ---------- the bill (uploaded after the fact) ----------

def test_bill_upload_needs_a_file(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]
    res = who.post(f"/api/cash-purchases/{entry_id}/bill", data={})
    assert res.status_code == 422


def test_bill_upload_and_delete_by_the_logger(app, admin_client):
    import io
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]

    res = who.post(f"/api/cash-purchases/{entry_id}/bill", data={"bill": (io.BytesIO(b"fake"), "bill.jpg", "image/jpeg")},
                    content_type="multipart/form-data")
    assert res.status_code == 201 and res.get_json()["entry"]["bill_url"]

    res = who.delete(f"/api/cash-purchases/{entry_id}/bill")
    assert res.status_code == 200 and res.get_json()["entry"]["bill_url"] is None


def test_bill_upload_blocked_for_someone_else(app, admin_client):
    import io
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    entry_id = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]

    other, _ = worker_user(app, name="Other Worker", pin="193857")
    res = other.post(f"/api/cash-purchases/{entry_id}/bill", data={"bill": (io.BytesIO(b"fake"), "bill.jpg", "image/jpeg")},
                      content_type="multipart/form-data")
    assert res.status_code == 403

    # the admin/accountant can still attach one on someone else's behalf
    res = admin_client.post(f"/api/cash-purchases/{entry_id}/bill", data={"bill": (io.BytesIO(b"fake"), "bill.jpg", "image/jpeg")},
                                content_type="multipart/form-data")
    assert res.status_code == 201


# ---------- its own page, next to Fooding (kohal, 2026-10-21) ----------
#
# "this pending approval should have its own block next to fooding. named as purchase approval - this is
# only visisble to admin. inside this there will be approvals and alocate cash (same as fooding types)."

def test_purchase_approvals_page_is_admin_or_accountant_only(client, accounts_client, admin_client):
    assert client.get("/purchase-approvals").status_code == 403
    assert accounts_client.get("/purchase-approvals").status_code == 200
    assert admin_client.get("/purchase-approvals").status_code == 200


def test_an_ordinary_employee_never_sees_the_purchase_approval_tile(app):
    who, wid = worker_user(app)
    html = who.get("/me").get_data(as_text=True)
    assert "Purchase approval" not in html
    assert who.get("/purchase-approvals").status_code == 403


def test_admin_and_accountant_get_a_purchase_approval_tile_next_to_fooding(admin_client, accounts_client):
    for who in (admin_client, accounts_client):
        html = who.get("/me").get_data(as_text=True)
        assert html.count('href="/purchase-approvals"') == 1 and "Purchase approval" in html
        assert 'href="/fooding"' in html   # both tiles together, same grid


def test_the_purchase_approval_tile_shows_how_many_are_pending(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"})
    who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Cement", "amount": "400"})

    html = admin_client.get("/me").get_data(as_text=True)
    assert "2 pending" in html


def test_the_purchase_approval_tile_shows_nothing_when_theres_no_queue(admin_client):
    html = admin_client.get("/me").get_data(as_text=True)
    assert "Purchase approval" in html
    # no "X pending" sum line when the queue is empty, same as Fooding shows no count at zero
    assert "0 pending" not in html


# ---------- Allocated cash & balance subtab (kohal, 2026-10-21) ----------
#
# "allocate cash should be a button and then this form should open. and the subtab should be allocated cash
# and balance and their it should show employees to whom cash is allocated and how much they have balance
# rn. clicking on one employee should show the history of cash expense and whether approved or rejected."

def test_accounts_needs_admin_or_accountant(client, accounts_client, admin_client):
    assert client.get("/api/cash-purchases/accounts").status_code == 403
    assert accounts_client.get("/api/cash-purchases/accounts").status_code == 200
    assert admin_client.get("/api/cash-purchases/accounts").status_code == 200


def test_accounts_only_lists_workers_whove_actually_been_given_cash(app, admin_client):
    who, wid = worker_user(app)
    never_given = add_worker("Never Given Anything")
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "1500", "payment_mode": "CASH"})

    data = admin_client.get("/api/cash-purchases/accounts").get_json()
    ids = [a["worker_id"] for a in data["accounts"]]
    assert wid in ids and never_given not in ids
    row = next(a for a in data["accounts"] if a["worker_id"] == wid)
    assert row["given_total"] == 1500.0 and row["spent_total"] == 0.0 and row["remaining"] == 1500.0


def test_accounts_includes_workers_and_payment_modes_for_the_give_sheet(admin_client):
    add_worker("Ramesh Welder")
    data = admin_client.get("/api/cash-purchases/accounts").get_json()
    assert any(w["name"] == "Ramesh Welder" for w in data["workers"])
    assert data["payment_modes"] == ["VK PP BB", "GR CANARA BANK", "VK GPAY SBI", "GR BB", "CASH", "GR BOB", "GR YES BANK", "CASH DHANBAD", "CASH IN HAND DHANBAD", "YES BANK", "GR BB DHANBAD NEW"]


def test_worker_history_needs_admin_or_accountant(app, client, admin_client):
    who, wid = worker_user(app)
    assert client.get(f"/api/cash-purchases/{wid}").status_code == 403
    assert admin_client.get(f"/api/cash-purchases/{wid}").status_code == 200


def test_worker_history_shows_every_entry_regardless_of_status(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    e1 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"}).get_json()["entry"]["id"]
    e2 = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Cement", "amount": "400"}).get_json()["entry"]["id"]
    admin_client.post(f"/api/cash-purchases/{e1}/approve")
    admin_client.post(f"/api/cash-purchases/{e2}/reject")

    data = admin_client.get(f"/api/cash-purchases/{wid}").get_json()
    assert data["worker"]["name"] == "Deepak Daily"
    assert data["account"]["remaining"] == 1100.0
    statuses = {e["id"]: e["status"] for e in data["entries"]}
    assert statuses[e1] == "approved" and statuses[e2] == "rejected"


def test_worker_history_for_a_worker_never_given_cash_shows_no_account(admin_client):
    wid = add_worker("Never Given Anything")
    data = admin_client.get(f"/api/cash-purchases/{wid}").get_json()
    assert data["account"] is None and data["entries"] == []


def test_worker_history_for_an_unknown_worker_is_a_404(admin_client):
    assert admin_client.get("/api/cash-purchases/999999").status_code == 404


# ---------- cash requests (kohal, 2026-10-21): the employee's own ask, before anything is given ----------

def test_requesting_cash_needs_a_worker_row(client):
    assert client.post("/api/cash-purchases/requests", json={"amount": "500"}).status_code == 404


def test_only_admin_or_accountant_can_see_pending_requests(client, accounts_client, admin_client):
    assert client.get("/api/cash-purchases/requests").status_code == 403
    assert accounts_client.get("/api/cash-purchases/requests").status_code == 200
    assert admin_client.get("/api/cash-purchases/requests").status_code == 200


def test_requesting_cash_creates_a_pending_request(app):
    who, wid = worker_user(app)
    res = who.post("/api/cash-purchases/requests", json={"amount": "5000", "note": "Fuel for the week"})
    assert res.status_code == 201
    req = res.get_json()["request"]
    assert req["worker_id"] == wid and req["amount"] == 5000.0 and req["status"] == "pending"
    assert req["note"] == "Fuel for the week"


def test_a_daily_wage_worker_cannot_request_cash(app):
    """kohal, 2026-10-21: "daily wages employee should not be able to request for cash" - their pay
    settles day by day already. Doesn't touch the rest of the feature: the admin can still give them cash
    unprompted, and they can still log what they bought with it (test_logging_a_purchase_creates_a_pending_
    entry already covers that with the default worker_user, now a contractor - see worker_user itself)."""
    who, wid = worker_user(app, employment_type="daily_wages")
    res = who.post("/api/cash-purchases/requests", json={"amount": "2000"})
    assert res.status_code == 403
    assert who.get("/api/cash-purchases/me").get_json()["can_request"] is False


def test_a_non_daily_wage_worker_can_request_cash(app):
    who, wid = worker_user(app, employment_type="contractor")
    assert who.get("/api/cash-purchases/me").get_json()["can_request"] is True
    assert who.post("/api/cash-purchases/requests", json={"amount": "2000"}).status_code == 201


def test_request_amount_must_be_a_positive_number(app):
    who, wid = worker_user(app)
    assert who.post("/api/cash-purchases/requests", json={"amount": "0"}).status_code == 422
    assert who.post("/api/cash-purchases/requests", json={"amount": "not-a-number"}).status_code == 422


def test_cannot_have_two_pending_requests_at_once(app):
    who, wid = worker_user(app)
    who.post("/api/cash-purchases/requests", json={"amount": "2000"})
    res = who.post("/api/cash-purchases/requests", json={"amount": "3000"})
    assert res.status_code == 409


def test_a_new_request_is_fine_once_the_old_one_is_resolved(app, admin_client):
    who, wid = worker_user(app)
    first = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    admin_client.post(f"/api/cash-purchases/requests/{first['id']}/reject", json={})
    second = who.post("/api/cash-purchases/requests", json={"amount": "3000"})
    assert second.status_code == 201


def test_own_requests_show_up_in_my_cash_purchases(app, admin_client):
    who, wid = worker_user(app)
    who.post("/api/cash-purchases/requests", json={"amount": "2000"})
    data = who.get("/api/cash-purchases/me").get_json()
    assert len(data["requests"]) == 1 and data["requests"][0]["amount"] == 2000.0


def test_pending_requests_list_includes_workers_and_payment_modes(app, admin_client):
    who, wid = worker_user(app)
    who.post("/api/cash-purchases/requests", json={"amount": "2000"})
    data = admin_client.get("/api/cash-purchases/requests").get_json()
    assert len(data["requests"]) == 1 and data["requests"][0]["worker_id"] == wid
    assert any(w["id"] == wid for w in data["workers"]) and data["payment_modes"]


def test_rejecting_a_request_gives_nothing_and_closes_it(app, admin_client):
    who, wid = worker_user(app)
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    res = admin_client.post(f"/api/cash-purchases/requests/{req['id']}/reject", json={})
    assert res.status_code == 200 and res.get_json()["request"]["status"] == "rejected"
    assert admin_client.get("/api/cash-purchases/requests").get_json()["requests"] == []
    assert who.get("/api/cash-purchases/me").get_json()["account"] is None


def test_cannot_reject_an_already_resolved_request(app, admin_client):
    who, wid = worker_user(app)
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    admin_client.post(f"/api/cash-purchases/requests/{req['id']}/reject", json={})
    res = admin_client.post(f"/api/cash-purchases/requests/{req['id']}/reject", json={})
    assert res.status_code == 409


def test_rejecting_an_unknown_request_is_a_404(admin_client):
    assert admin_client.post("/api/cash-purchases/requests/999999/reject", json={}).status_code == 404


def test_only_admin_or_accountant_can_reject_a_request(client, app):
    who, wid = worker_user(app)
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    assert client.post(f"/api/cash-purchases/requests/{req['id']}/reject", json={}).status_code == 403


def test_giving_cash_against_a_request_fulfils_it(app, admin_client):
    who, wid = worker_user(app)
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    res = admin_client.post(f"/api/cash-purchases/{wid}/give",
                                json={"amount": "2000", "payment_mode": "CASH", "request_id": req["id"]})
    assert res.status_code == 200 and res.get_json()["account"]["given_total"] == 2000.0
    resolved = who.get("/api/cash-purchases/me").get_json()["requests"][0]
    assert resolved["status"] == "fulfilled" and resolved["resolved_by_name"]


def test_giving_cash_with_an_already_resolved_request_id_is_rejected(app, admin_client):
    who, wid = worker_user(app)
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    admin_client.post(f"/api/cash-purchases/requests/{req['id']}/reject", json={})
    res = admin_client.post(f"/api/cash-purchases/{wid}/give",
                                json={"amount": "2000", "payment_mode": "CASH", "request_id": req["id"]})
    assert res.status_code == 422


def test_giving_cash_with_a_request_for_a_different_worker_is_rejected(app, admin_client):
    who, wid = worker_user(app, name="Requester")
    req = who.post("/api/cash-purchases/requests", json={"amount": "2000"}).get_json()["request"]
    other_id = add_worker("Someone Else")
    res = admin_client.post(f"/api/cash-purchases/{other_id}/give",
                                json={"amount": "2000", "payment_mode": "CASH", "request_id": req["id"]})
    assert res.status_code == 422


def test_giving_cash_without_a_request_id_still_works_as_before(admin_client):
    wid = add_worker()
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "1000", "payment_mode": "CASH"})
    assert res.status_code == 200


def test_requests_count_toward_the_purchase_approval_tiles_pending_sum(app, admin_client):
    who, wid = worker_user(app)
    who.post("/api/cash-purchases/requests", json={"amount": "2000"})
    html = admin_client.get("/me").get_data(as_text=True)
    assert "1 pending" in html


# ---------- each subtab knows the other subtabs' counts too, for their own badges ----------
# (kohal, 2026-10-21: "should show the count of request in the subtab ust like in material reuest in
# inventory") - pending/pending_requests/accounts each return both counts, the same bundling pattern
# app/inventory.py's own tabs use (pending_request_count/restock_count on every one of its 3 endpoints).

def test_each_subtab_response_carries_both_pending_counts(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Diesel", "amount": "900"})
    who.post("/api/cash-purchases/requests", json={"amount": "3000"})

    pending = admin_client.get("/api/cash-purchases/pending").get_json()
    assert len(pending["pending"]) == 1 and pending["pending_request_count"] == 1

    requests = admin_client.get("/api/cash-purchases/requests").get_json()
    assert len(requests["requests"]) == 1 and requests["pending_purchase_count"] == 1

    accounts = admin_client.get("/api/cash-purchases/accounts").get_json()
    assert accounts["pending_purchase_count"] == 1 and accounts["pending_request_count"] == 1


def test_an_employees_page_lists_the_cash_given_to_them_with_dates(admin_client):
    wid = add_worker()
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH", "note": "For site"})
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500", "payment_mode": "GR BB"})
    data = admin_client.get(f"/api/cash-purchases/{wid}").get_json()
    assert [(t["amount"], t["payment_mode"]) for t in data["topups"]] == [(500.0, "GR BB"), (2000.0, "CASH")]
    assert data["topups"][1]["note"] == "For site" and data["topups"][0]["entry_date"]


def _wallet_worker(allotted="1000"):
    from datetime import date as _d
    from app.models import FoodingAccount
    wid = add_worker("Fooding Fred")
    w = db.session.get(Worker, wid)
    w.fooding_opt_in = True
    db.session.add(FoodingAccount(worker=w, anchor_date=_d.today(), allotted_total=Decimal(allotted),
                                  deducted_total=Decimal("0"), is_paused=True))      # paused, so no daily food muddies the sums
    db.session.commit()
    return wid


def test_cash_for_a_fooding_worker_comes_out_of_their_fooding_balance(admin_client):
    wid = _wallet_worker("1000")
    # No account is needed or asked for.
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "400", "note": "Pipes"})
    assert res.status_code == 200 and res.get_json()["account"]["given_total"] == 400.0

    reg = admin_client.get(f"/api/fooding/{wid}").get_json()
    assert reg["fooding"]["remaining"] == 600.0
    expense = [e for e in reg["entries"] if e["kind"] == "expense"][0]
    assert (expense["amount"], expense["purpose"]) == (400.0, "Cash for purchases: Pipes")
    # ... and no bank / cash account of the admin's is debited.
    assert all(a["debits"] == 0 and a["credits"] == 0 for a in admin_client.get("/api/accounts").get_json()["accounts"])


def test_cash_for_a_fooding_worker_cannot_exceed_their_fooding_balance(admin_client):
    wid = _wallet_worker("300")
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "500"})
    assert res.status_code == 422 and "Only" in res.get_json()["fields"]["amount"] and "300" in res.get_json()["fields"]["amount"]
    assert admin_client.get(f"/api/fooding/{wid}").get_json()["fooding"]["remaining"] == 300.0
    assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "300"}).status_code == 200
    assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "1"}).status_code == 422


def test_cash_for_someone_without_a_fooding_wallet_still_needs_an_account(admin_client):
    wid = add_worker("No Wallet")
    assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "100"}).status_code == 422


def _wallet_user(app, allotted="1000", employment_type="contractor"):
    from datetime import date as _d
    from app.models import FoodingAccount
    who, wid = worker_user(app, name="Sunny Wallet", employment_type=employment_type)
    w = db.session.get(Worker, wid)
    w.fooding_opt_in = True
    db.session.add(FoodingAccount(worker=w, anchor_date=_d.today(), allotted_total=Decimal(allotted),
                                  deducted_total=Decimal("0"), is_paused=True))
    db.session.commit()
    return who, wid


def test_a_non_daily_wage_worker_on_the_fooding_wallet_can_request_cash_up_to_their_balance(app, admin_client):
    who, wid = _wallet_user(app, "1000")
    assert who.get("/api/cash-purchases/me").get_json()["can_request"] is True
    over = who.post("/api/cash-purchases/requests", json={"amount": "1500"})
    assert over.status_code == 422 and "1,000" in over.get_json()["fields"]["amount"]

    req = who.post("/api/cash-purchases/requests", json={"amount": "600", "note": "Pipes"})
    assert req.status_code == 201
    rid = req.get_json()["request"]["id"]
    # The admin fulfils it: no account to pick, and it comes out of the worker's fooding balance.
    res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "600", "request_id": rid})
    assert res.status_code == 200
    assert admin_client.get(f"/api/fooding/{wid}").get_json()["fooding"]["remaining"] == 400.0
    assert who.get("/api/cash-purchases/me").get_json()["requests"][0]["status"] == "fulfilled"


def test_a_daily_wage_worker_cannot_request_cash_even_with_a_fooding_wallet(app):
    """kohal, 2026-11-02: "for daily wages, remove this request cash" - the wallet tops itself up instead."""
    who, wid = _wallet_user(app, "1000", employment_type="daily_wages")
    assert who.get("/api/cash-purchases/me").get_json()["can_request"] is False
    assert who.post("/api/cash-purchases/requests", json={"amount": "100"}).status_code == 403


def test_a_wallet_worker_with_nothing_left_cannot_request_cash(app):
    who, wid = _wallet_user(app, "0")
    res = who.post("/api/cash-purchases/requests", json={"amount": "100"})
    assert res.status_code == 422 and "nothing left" in res.get_json()["fields"]["amount"]


def test_the_give_cash_lists_carry_who_gets_paid_for_the_payment_app_but_only_for_the_admin(app, admin_client, accounts_client):
    wid = add_worker("Pays By Phone")
    w = db.session.get(Worker, wid)
    w.upi_id, w.phone = "pay@ybl", "9000000002"
    db.session.commit()
    row = next(x for x in admin_client.get("/api/cash-purchases/accounts").get_json()["workers"] if x["id"] == wid)
    assert row["upi_id"] == "pay@ybl" and row["phone"] == "9000000002"
    seen = next(x for x in accounts_client.get("/api/cash-purchases/accounts").get_json()["workers"] if x["id"] == wid)
    assert "upi_id" not in seen and "phone" not in seen              # the accountant doesn't pay, so doesn't get them


# ---------- category: material gets stocked in on approval (kohal, 2026-11-04) ----------

def test_a_purchase_must_have_a_category(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"material_name": "Diesel", "amount": "80"})
    assert res.status_code == 422 and res.get_json()["fields"]["category"] == "Choose a category"
    res = who.post("/api/cash-purchases/me", json={"category": "food", "material_name": "Diesel", "amount": "80"})
    assert res.status_code == 422 and "category" in res.get_json()["fields"]


def test_a_material_purchase_needs_a_quantity_and_unit(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "material", "material_name": "Cement", "amount": "400"})
    fields = res.get_json()["fields"]
    assert res.status_code == 422 and "quantity" in fields and "unit" in fields


def _material_purchase(who, **extra):
    body = {"category": "material", "material_name": "Cement", "quantity": "10", "unit": "bags",
            "amount": "4000", "supplier": "Shree Traders", **extra}
    return who.post("/api/cash-purchases/me", json=body).get_json()["entry"]["id"]


def test_approving_a_material_purchase_stocks_it_in(app, admin_client):
    from app.models import Material, MaterialMovement, Supplier
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    entry_id = _material_purchase(who)
    assert Material.query.count() == 0                      # nothing in stock while it is pending
    res = admin_client.post(f"/api/cash-purchases/{entry_id}/approve")
    assert res.status_code == 200 and res.get_json()["entry"]["stocked"] is True
    material = Material.query.filter_by(name="Cement").one()
    assert float(material.stock_qty) == 10.0 and float(material.avg_rate) == 400.0 and material.unit == "bags"
    movement = MaterialMovement.query.one()
    assert movement.kind == "in" and movement.status == "approved" and movement.payment_mode == "cash"
    assert movement.payment_account == ""                   # the cash already left an account when it was given
    assert movement.supplier.name == "Shree Traders" and Supplier.query.count() == 1


def test_a_material_purchase_tops_up_an_existing_material_by_name(app, admin_client):
    from app.models import Material
    admin_client.post("/api/inventory/materials", json={"name": "Cement", "unit": "bags"})
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    admin_client.post(f"/api/cash-purchases/{_material_purchase(who, material_name='cement')}/approve")
    assert Material.query.count() == 1 and float(Material.query.one().stock_qty) == 10.0


def test_other_expenses_and_rejected_purchases_never_touch_stock(app, admin_client):
    from app.models import Material, MaterialMovement
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    other = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Toll", "amount": "80"}).get_json()["entry"]["id"]
    rejected = _material_purchase(who)
    assert admin_client.post(f"/api/cash-purchases/{other}/approve").status_code == 200
    assert admin_client.post(f"/api/cash-purchases/{rejected}/reject").status_code == 200
    assert Material.query.count() == 0 and MaterialMovement.query.count() == 0


def test_the_log_form_gets_the_materials_and_suppliers_to_search(app, admin_client):
    admin_client.post("/api/inventory/materials", json={"name": "Cement", "unit": "bags"})
    admin_client.post("/api/inventory/suppliers", json={"name": "Shree Traders"})
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    data = who.get("/api/cash-purchases/me").get_json()
    assert {"name": "Cement", "unit": "bags"} in data["materials"]
    assert "Shree Traders" in data["suppliers"]


def test_gst_makes_the_amount_spent_cost_plus_gst_and_flows_into_stock(app, admin_client):
    from app.models import Material, MaterialMovement
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "material", "material_name": "Cement", "quantity": "10",
                                                    "unit": "bags", "amount": "1000", "gst_percent": "18"})
    entry = res.get_json()["entry"]
    assert res.status_code == 201 and entry["amount"] == 1180.0 and entry["gst_amount"] == 180.0 and entry["gst_percent"] == 18.0
    admin_client.post(f"/api/cash-purchases/{entry['id']}/approve")
    assert who.get("/api/cash-purchases/me").get_json()["account"]["spent_total"] == 1180.0   # GST is cash spent too
    mv = MaterialMovement.query.one()
    assert float(mv.amount) == 1000.0 and float(mv.gst_amount) == 180.0 and float(mv.total_cost) == 1180.0
    assert float(Material.query.one().avg_rate) == 100.0                                       # stock is valued before GST


def test_gst_percent_must_be_between_0_and_100(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "material", "material_name": "Cement", "quantity": "1", "unit": "bag", "amount": "80", "gst_percent": "101"})
    assert res.status_code == 422 and "gst_percent" in res.get_json()["fields"]


def test_gst_only_applies_to_material_purchases(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "5000", "payment_mode": "CASH"})
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Toll", "amount": "100", "gst_percent": "18"})
    entry = res.get_json()["entry"]
    assert res.status_code == 201 and entry["amount"] == 100.0 and entry["gst_amount"] == 0.0


# ---------- admin purchases (kohal, 2026-11-04) ----------

def _admin_purchase(admin_client, **extra):
    body = {"category": "material", "material_name": "Cement", "quantity": "10", "unit": "bags", "amount": "1000",
            "gst_percent": "18", "supplier": "Shree Traders", "payment_account": "GR BB", **extra}
    return admin_client.post("/api/admin-purchases", json=body)


def test_an_admin_material_purchase_is_saved_and_stocked_in_at_once(app, admin_client):
    from app.models import Material, MaterialMovement
    res = _admin_purchase(admin_client)
    entry = res.get_json()["entry"]
    assert res.status_code == 201 and entry["amount"] == 1180.0 and entry["gst_amount"] == 180.0 and entry["stocked"] is True
    assert float(Material.query.filter_by(name="Cement").one().stock_qty) == 10.0
    mv = MaterialMovement.query.one()
    assert mv.status == "approved" and mv.payment_mode == "cash" and mv.payment_account == "" and float(mv.total_cost) == 1180.0


def test_an_admin_purchase_shows_as_a_debit_on_its_account_once(app, admin_client):
    _admin_purchase(admin_client)
    admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": "Office expenses", "material_name": "Fuel", "amount": "300", "payment_account": "GR BB"})
    rows = admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"]
    debits = sorted((r["reason"], r["amount"]) for r in rows if r["kind"] == "debit")
    assert debits == [("Material purchase", 1180.0), ("Office expenses", 300.0)]       # an other expense shows its own kind (2026-11-09)       # the stock-in is not counted twice


def test_an_admin_other_expense_touches_no_stock(app, admin_client):
    from app.models import Material
    res = admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": "Office expenses", "material_name": "Fuel", "amount": "300", "payment_account": "CASH"})
    assert res.status_code == 201 and res.get_json()["entry"]["stocked"] is False and Material.query.count() == 0


def test_an_admin_purchase_needs_an_account_and_a_category(app, admin_client):
    res = admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": "Office expenses", "material_name": "Fuel", "amount": "300"})
    assert res.status_code == 422 and "payment_account" in res.get_json()["fields"]
    res = admin_client.post("/api/admin-purchases", json={"material_name": "Fuel", "amount": "300", "payment_account": "CASH"})
    assert res.status_code == 422 and "category" in res.get_json()["fields"]
    res = _admin_purchase(admin_client, payment_account="Nowhere")
    assert res.status_code == 422 and "payment_account" in res.get_json()["fields"]


def test_an_admin_material_purchase_on_credit_is_owed_to_the_supplier(app, admin_client):
    """kohal, 2026-12-13: Paid from can be Credit - no account is debited, the amount (GST included) shows beside the supplier."""
    from app.models import Material, MaterialMovement
    res = _admin_purchase(admin_client, payment_account="Credit")
    entry = res.get_json()["entry"]
    assert res.status_code == 201 and entry["payment_account"] == "Credit" and entry["stocked"] is True
    assert float(Material.query.filter_by(name="Cement").one().stock_qty) == 10.0                  # still stocked at once
    mv = MaterialMovement.query.one()
    assert mv.payment_mode == "credit" and mv.supplier.name == "Shree Traders" and float(mv.total_cost) == 1180.0

    listing = admin_client.get("/api/inventory/suppliers/credit").get_json()
    row = next(s for s in listing["suppliers"] if s["name"] == "Shree Traders")
    assert row["credit"] == 1180.0 and listing["total"] == 1180.0
    detail = admin_client.get(f"/api/inventory/suppliers/{row['id']}/credit").get_json()
    assert detail["credit"] == 1180.0 and detail["entries"][0]["total_cost"] == 1180.0


def test_a_credit_purchase_debits_no_account_and_the_payment_that_settles_it_does(app, admin_client):
    from app.accounts import all_rows
    _admin_purchase(admin_client, payment_account="Credit")
    assert not [r for r in all_rows() if r["kind"] == "debit"]                       # nothing paid out yet - not in Transactions either
    for name in ("GR BB", "CASH"):
        assert admin_client.get("/api/accounts/detail", query_string={"name": name}).get_json()["entries"] == []
    sid = admin_client.get("/api/inventory/suppliers/credit").get_json()["suppliers"][0]["id"]
    pay = admin_client.post(f"/api/inventory/suppliers/{sid}/payments", json={"amount": "500", "payment_account": "GR BB", "mode": "Cash"})
    assert pay.status_code in (200, 201)
    assert admin_client.get("/api/inventory/suppliers/credit").get_json()["suppliers"][0]["credit"] == 680.0
    debits = [(r["reason"], r["amount"]) for r in all_rows() if r["kind"] == "debit"]
    assert debits == [("Supplier payment", 500.0)]


def test_credit_is_for_a_material_purchase_with_a_supplier(app, admin_client):
    res = _admin_purchase(admin_client, payment_account="Credit", supplier="")
    assert res.status_code == 422 and "supplier" in res.get_json()["fields"]
    res = admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": "Office expenses", "material_name": "Fuel", "amount": "300", "payment_account": "Credit"})
    assert res.status_code == 422 and "payment_account" in res.get_json()["fields"]
    from app.models import MaterialMovement
    assert MaterialMovement.query.count() == 0


def test_a_credit_purchase_needs_no_balance_in_any_account(app, admin_client):
    # Paying from an empty account is refused; on credit nothing leaves one, so a large purchase still goes through.
    assert _admin_purchase(admin_client, payment_account="Credit", amount="9000000").status_code == 201


def test_a_supplier_is_matched_by_contact_number(app, admin_client):
    """kohal, 2026-12-13: Admin purchase's "add supplier" - the same number is the same supplier, a different number is a new one."""
    made = admin_client.post("/api/inventory/suppliers", json={"name": "Shree Traders", "phone": "+91 98765 43210"})
    assert made.status_code == 201
    admin_client.post("/api/inventory/suppliers", json={"name": "No Phone Co"})
    match = lambda phone: admin_client.get("/api/inventory/suppliers/match", query_string={"phone": phone}).get_json()["supplier"]
    assert match("9876543210")["name"] == "Shree Traders"                 # the +91 and the spaces make no difference
    assert match("098765-43210")["name"] == "Shree Traders"
    assert match("9876543211") is None                                    # one digit off is someone else
    assert match("12345") is None and match("") is None                   # too short to be a number
    assert admin_client.get("/api/inventory/suppliers/match").get_json()["supplier"] is None


def test_a_new_material_from_the_purchase_form_is_added_with_the_add_material_fields(app, admin_client):
    """The quick Add material sheet sends exactly the Add material form's own fields (name, unit, frequency, used in, notes), no purchase."""
    from app.models import Material
    res = admin_client.post("/api/inventory/materials", json={"name": "GI Bend 2 inch", "unit": "pcs", "frequency": "occasional",
                                                                "used_in": ["Hydrant", "Sprinkler"], "notes": "elbows"})
    assert res.status_code == 201
    m = Material.query.filter_by(name="GI Bend 2 inch").one()
    assert m.unit == "pcs" and m.frequency == "occasional" and float(m.stock_qty) == 0.0
    # ... and a purchase of it then finds that material by name instead of creating a second one
    assert _admin_purchase(admin_client, material_name="GI Bend 2 inch", unit="pcs").status_code == 201
    assert Material.query.filter_by(name="GI Bend 2 inch").count() == 1 and float(Material.query.filter_by(name="GI Bend 2 inch").one().stock_qty) == 10.0


def test_only_the_admin_can_use_admin_purchases(app, accounts_client, client):
    assert accounts_client.get("/api/admin-purchases").status_code == 403
    assert accounts_client.post("/api/admin-purchases", json={}).status_code == 403
    assert client.get("/api/admin-purchases").status_code == 403


def test_the_employee_cash_flow_is_for_project_managers_and_accountants_only(app, admin_client):
    """kohal, 2026-11-05: "everything of the cash flow stays but only for project manager, accountant and admin"."""
    from app.models import Role
    db.session.add(Role(key="project_manager_chandrapur", name="Project manager Chandrapur"))     # a custom role on prod, not in the seed
    db.session.commit()
    for name, role, allowed in (("Pm Person", "project_manager", True), ("Chandrapur Pm", "project_manager_chandrapur", True),
                                ("Acc Person", "accounts", True), ("Helper Person", "helper", False), ("Welder Person", "welder", False)):
        who, wid = worker_user(app, name=name, pin="285193", role=role)
        admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
        mine = who.get("/api/cash-purchases/me")
        assert (mine.status_code == 200) is allowed, role                       # the section's own data - a 404 hides it
        request = who.post("/api/cash-purchases/requests", json={"amount": "500"})
        logged = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Toll", "amount": "80"})
        assert (request.status_code == 201) is allowed and (logged.status_code == 201) is allowed, role
        if allowed:
            assert mine.get_json()["can_request"] is True and mine.get_json()["account"]["given_total"] == 2000.0
        else:
            assert request.status_code in (403, 404) and logged.status_code == 404


# ---------- who the admin may give cash to (kohal, 2026-11-05) ----------

def test_the_admin_can_give_cash_only_to_project_managers_accountants_and_daily_wage_workers(app, admin_client):
    pm, acc = add_worker("Pm Person", "project_manager"), add_worker("Acc Person", "accounts")
    helper, nobody = add_worker("Helper Person", "helper"), None
    with app.app_context():
        loose = Worker(name="No Sign In", category="manpower")              # no login at all, so no way to log a purchase
        db.session.add(loose)
        db.session.commit()
        nobody = loose.id
    for wid in (pm, acc):
        assert admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "100", "payment_mode": "CASH"}).status_code == 200
    for wid in (helper, nobody):
        res = admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "100", "payment_mode": "CASH"})
        assert res.status_code == 422 and "project managers and accountants" in res.get_json()["fields"]["worker_id"]
    assert db.session.get(Worker, helper).cash_account is None                # nothing was created
    with app.app_context():
        wage = Worker(name="Daily Dev", category="manpower", employment_type="daily_wages", wage_amount=Decimal("500"))
        db.session.add(wage)
        db.session.commit()
        wage_id = wage.id
    # a daily-wage worker is eligible too (their cash comes from the fooding balance - refused here only for having none yet)
    res = admin_client.post(f"/api/cash-purchases/{wage_id}/give", json={"amount": "100", "payment_mode": "CASH"})
    assert "project managers and accountants" not in str(res.get_json().get("fields", {}).get("worker_id", ""))


def test_the_allocate_cash_pickers_list_those_roles_and_daily_wage_workers(app, admin_client):
    pm, acc, helper = add_worker("Pm Person", "project_manager"), add_worker("Acc Person", "accounts"), add_worker("Helper Person", "helper")
    wage = Worker(name="Daily Dev", category="manpower", employment_type="daily_wages", wage_amount=Decimal("500"))
    db.session.add(wage)
    db.session.commit()
    for url in ("/api/cash-purchases/pending", "/api/cash-purchases/accounts", "/api/cash-purchases/requests"):
        ids = {w["id"] for w in admin_client.get(url).get_json()["workers"]}
        assert ids == {pm, acc, wage.id}, url


def test_cash_for_a_daily_wage_worker_still_comes_out_of_their_fooding_balance(app, admin_client):
    """Three separate flows (kohal, 2026-11-05): cash for purchases (project managers and accountants), petrol cash (petrol
    payouts) and fooding cash (the admin's allotment to daily-wage workers). A daily-wage worker can still be given cash for
    small things such as petrol servicing - it comes out of their fooding balance, never out of an account."""
    daily = Worker(name="Dinesh Daily", category="manpower", employment_type="daily_wages", wage_amount=Decimal("500"), fooding_opt_in=True)
    db.session.add(daily)
    db.session.commit()
    asked = admin_client.post(f"/api/fooding/{daily.id}/allot", json={"amount": 1500, "payment_mode": "CASH"})
    assert asked.status_code == 200, asked.get_json()
    assert admin_client.post(f"/api/fooding/requests/{asked.get_json()['request']['id']}/approve").status_code == 200
    given = admin_client.post(f"/api/cash-purchases/{daily.id}/give", json={"amount": "400", "note": "Bike service"})
    assert given.status_code == 200 and given.get_json()["account"]["given_total"] == 400.0
    listing = admin_client.get("/api/fooding").get_json()["workers"]
    assert next(w for w in listing if w["worker_id"] == daily.id)["remaining"] == 1100.0


def test_a_material_with_broken_stock_history_gets_a_clear_message_not_a_server_error(app, admin_client):
    """kohal, 2026-11-08 (a "server encountered an internal error" on Purchase approval): when an earlier issue of the material
    already uses more than was in stock, approving says which entry to fix and leaves the purchase pending."""
    from datetime import date
    from decimal import Decimal
    from app.models import CashPurchase, Material, MaterialMovement
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "1000", "payment_mode": "CASH"})
    m = Material(name="PO Red Paint", unit="Ltr", stock_qty=Decimal("0"), avg_rate=Decimal("0"))
    db.session.add(m)
    db.session.flush()
    db.session.add(MaterialMovement(material=m, kind="out", quantity=Decimal("2"), rate=Decimal("0"), amount=Decimal("0"),
                                    entry_date=date(2026, 11, 1), status="approved"))
    db.session.commit()
    eid = _material_purchase(who, material_name="PO Red Paint", quantity="1", unit="Ltr", amount="320")
    res = admin_client.post(f"/api/cash-purchases/{eid}/approve")
    assert res.status_code == 422
    assert "PO Red Paint" in res.get_json()["error"] and "2026-11-01" in res.get_json()["error"]
    assert db.session.get(CashPurchase, eid).status == "pending" and MaterialMovement.query.count() == 1


def test_bank_emi_and_self_expenses_are_kinds_of_expense(app, admin_client):
    """kohal, 2026-11-25: "in admin purchase > other expenses > expense type add Bank emi and self expenses as well"."""
    heads = admin_client.get("/api/admin-purchases").get_json()["expense_heads"]
    assert "Bank EMI" in heads and "Self expenses" in heads and heads[-1] == "Misc expenses"
    for head, amount in (("Bank EMI", "15000"), ("Self expenses", "800")):
        res = admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": head, "material_name": head, "amount": amount, "payment_account": "GR BB"})
        assert res.status_code == 201 and res.get_json()["entry"]["expense_head"] == head
    rows = admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"]
    assert sorted((r["reason"], r["amount"]) for r in rows) == [("Bank EMI", 15000.0), ("Self expenses", 800.0)]


def test_the_admin_purchase_says_which_kind_of_expense(app, admin_client):
    """kohal, 2026-11-09: "only in the admin purchase, these categories should be visible" - required there for Other expenses,
    not asked of an employee's own logged purchase."""
    base = {"category": "other", "material_name": "Bus fare", "amount": "120", "payment_account": "CASH"}
    assert "Chandrapur office expenses" in admin_client.get("/api/admin-purchases").get_json()["expense_heads"]
    res = admin_client.post("/api/admin-purchases", json=base)
    assert res.status_code == 422 and "expense_head" in res.get_json()["fields"]
    res = admin_client.post("/api/admin-purchases", json={**base, "expense_head": "Bribes"})
    assert res.status_code == 422 and "expense_head" in res.get_json()["fields"]
    res = admin_client.post("/api/admin-purchases", json={**base, "expense_head": "Travelling expenses"})
    assert res.status_code == 201 and res.get_json()["entry"]["expense_head"] == "Travelling expenses"
    rows = admin_client.get("/api/accounts/detail", query_string={"name": "CASH"}).get_json()["entries"]
    assert [(r["reason"], r["amount"]) for r in rows] == [("Travelling expenses", 120.0)]
    # a material purchase needs none
    res = admin_client.post("/api/admin-purchases", json={"category": "material", "material_name": "Cement", "quantity": "2", "unit": "bags",
                                                         "amount": "800", "payment_account": "CASH", "expense_head": "Travelling expenses"})
    assert res.status_code == 201 and res.get_json()["entry"]["expense_head"] == ""


def test_an_employees_logged_purchase_has_no_expense_type(app, admin_client):
    who, wid = worker_user(app)
    admin_client.post(f"/api/cash-purchases/{wid}/give", json={"amount": "2000", "payment_mode": "CASH"})
    assert "expense_heads" not in who.get("/api/cash-purchases/me").get_json()
    res = who.post("/api/cash-purchases/me", json={"category": "other", "material_name": "Bus fare", "amount": "120"})
    assert res.status_code == 201 and "expense_head" not in res.get_json()["entry"]
