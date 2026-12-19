"""Whoever we allocate cash to never names a bank account (kohal, 2026-12-16): their project expense or commission part comes out of their
own cash, and only once the admin approves it in Expense approval."""

from app.models import CashPurchase, CommissionPayment, ProjectExpense, Worker
from app.timeutil import today_local
from test_projects import project_with_amount


def _cash(admin_client, user, amount="5000"):
    wid = Worker.query.filter_by(user_code=user.code).first()
    if wid is None:
        from app.auth import sync_worker_for_user
        from app.extensions import db
        sync_worker_for_user(user)
        db.session.commit()
        wid = Worker.query.filter_by(user_code=user.code).first()
    res = admin_client.post(f"/api/cash-purchases/{wid.id}/give", json={"amount": amount, "payment_mode": "GR BB"})
    assert res.status_code == 200, res.get_json()
    return wid.id


def _balance(admin_client, wid):
    return admin_client.get(f"/api/cash-purchases/{wid}").get_json()["account"]["remaining"]


def _expense(client, pid, **over):
    body = {"category": "Travelling", "note": "Bus to site", "person_name": "Ravi", "amount": "700", "payment_account": "", **over}
    return client.post(f"/api/projects/{pid}/tally-expenses", json=body)


def _commission(client, pid, **over):
    body = {"person_name": "Outside agent", "amount": "1000", **over}
    return client.post(f"/api/projects/{pid}/expenses", json=body)


def _ledger(admin_client):
    return admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"]


def _waiting(admin_client):
    projects = admin_client.get("/api/projects/expense-approvals").get_json()["projects"]
    return [e for p in projects for e in admin_client.get(f"/api/projects/{p['id']}").get_json()["waiting_expenses"]]


def _decide(client, entry_id, action="approve"):
    return client.post(f"/api/cash-purchases/{entry_id}/{action}")


def test_an_accountants_expense_waits_and_then_comes_off_their_cash(client, admin_client, accounts, accounts_client):
    pid = project_with_amount(client, admin_client, 100000)
    wid = _cash(admin_client, accounts)
    before = _ledger(admin_client)

    body = _expense(accounts_client, pid).get_json()
    assert body["expenses"] == [] and body["total_tally_expense"] == 0 and body["my_cash"] == 5000
    assert [(w["material_name"], w["amount"]) for w in body["waiting_expenses"]] == [("Travelling", 700.0)]
    assert _balance(admin_client, wid) == 5000

    entry = _waiting(admin_client)[0]
    assert entry["project_id"] == pid and entry["project_code"] and entry["paid_to"] == "Ravi"
    assert _decide(accounts_client, entry["id"]).status_code == 403          # only the admin approves
    assert _decide(admin_client, entry["id"]).status_code == 200

    body = admin_client.get(f"/api/projects/{pid}").get_json()
    [expense] = body["expenses"]
    assert (expense["category"], expense["amount"], expense["person_name"], expense["cash_from"]) == ("Travelling", 700.0, "Ravi", accounts.name)
    assert body["waiting_expenses"] == [] and body["total_tally_expense"] == 700
    assert _balance(admin_client, wid) == 4300
    assert _ledger(admin_client) == before                                  # no bank account is touched


def test_a_rejected_one_never_reaches_the_project(client, admin_client, accounts, accounts_client):
    pid = project_with_amount(client, admin_client, 100000)
    wid = _cash(admin_client, accounts)
    _expense(accounts_client, pid)
    assert _decide(admin_client, _waiting(admin_client)[0]["id"], "reject").status_code == 200
    assert admin_client.get(f"/api/projects/{pid}").get_json()["expenses"] == []
    assert _balance(admin_client, wid) == 5000


def test_they_cannot_name_a_bank_account_anywhere_on_the_expense_tab(client, admin_client, accounts, accounts_client, manager_client, manager):
    pid = project_with_amount(client, admin_client, 100000)
    admin_client.patch(f"/api/projects/{pid}", json={"manager_code": manager.code})
    _cash(admin_client, accounts)
    _cash(admin_client, manager)
    eid = _commission(admin_client, pid).get_json()["expenses"][0]["id"]
    tries = [_expense(accounts_client, pid, payment_account="GR BB")]
    for who in (accounts_client, manager_client):
        tries.append(_commission(who, pid, paid_now="100", payment_account="GR BB"))
        tries.append(who.post(f"/api/projects/{pid}/expenses/{eid}/payments", json={"amount": "100", "payment_account": "GR BB"}))
    for res in tries:
        assert res.status_code == 422 and "payment_account" in res.get_json()["fields"], res.get_json()
    assert CommissionPayment.query.count() == 0 and CashPurchase.query.count() == 0


def test_without_cash_given_they_cannot_record_a_payment(client, admin_client, accounts_client):
    pid = project_with_amount(client, admin_client, 100000)
    res = _expense(accounts_client, pid)
    assert res.status_code == 422 and "No cash" in res.get_json()["fields"]["amount"]


def test_a_managers_commission_part_waits_and_cannot_be_asked_twice(client, admin_client, manager, manager_client):
    pid = project_with_amount(client, admin_client, 100000)
    admin_client.patch(f"/api/projects/{pid}", json={"manager_code": manager.code})
    wid = _cash(admin_client, manager)
    body = _commission(manager_client, pid, paid_now="600").get_json()
    [commission] = body["expenses"]
    assert (commission["paid"], commission["waiting"]) == (0, 600)
    url = f"/api/projects/{pid}/expenses/{commission['id']}/payments"
    assert manager_client.post(url, json={"amount": "500"}).status_code == 422          # only 400 is left to ask for
    assert manager_client.post(url, json={"amount": "400"}).status_code == 201
    assert manager_client.delete(f"/api/projects/{pid}/expenses/{commission['id']}").status_code == 409

    for entry in _waiting(admin_client):
        assert _decide(admin_client, entry["id"]).status_code == 200
    [commission] = admin_client.get(f"/api/projects/{pid}").get_json()["expenses"]
    assert commission["paid"] == 1000 and {p["cash_from"] for p in commission["payments"]} == {manager.name}
    assert _balance(admin_client, wid) == 4000
    assert [r for r in _ledger(admin_client) if r["reason"] == "Commission"] == []


def test_approval_is_refused_when_the_commission_has_since_been_paid(client, admin_client, manager, manager_client):
    pid = project_with_amount(client, admin_client, 100000)
    admin_client.patch(f"/api/projects/{pid}", json={"manager_code": manager.code})
    wid = _cash(admin_client, manager)
    eid = _commission(manager_client, pid, paid_now="600").get_json()["expenses"][0]["id"]
    _cash(admin_client, manager, amount="1")                                  # unrelated: the wait survives other cash movements
    from app.extensions import db
    db.session.add(CommissionPayment(expense=db.session.get(ProjectExpense, eid), amount=1000, paid_date=today_local(), payment_account="GR BB"))
    db.session.commit()
    res = _decide(admin_client, _waiting(admin_client)[0]["id"])
    assert res.status_code == 409 and "still owed" in res.get_json()["error"]
    assert _balance(admin_client, wid) == 5001 and len(_waiting(admin_client)) == 1


def test_only_the_admin_changes_or_removes_and_the_cash_follows(client, admin_client, accounts, accounts_client):
    pid = project_with_amount(client, admin_client, 100000)
    wid = _cash(admin_client, accounts)
    _expense(accounts_client, pid)
    _decide(admin_client, _waiting(admin_client)[0]["id"])
    eid = ProjectExpense.query.one().id
    url = f"/api/projects/{pid}/tally-expenses/{eid}"
    change = {"category": "Travelling", "note": "Bus", "amount": "900", "payment_account": ""}
    assert accounts_client.patch(url, json=change).status_code == 403
    assert accounts_client.delete(url).status_code == 403
    assert admin_client.patch(url, json={**change, "payment_account": "GR BB"}).status_code == 422
    assert admin_client.patch(url, json=change).status_code == 200
    assert _balance(admin_client, wid) == 4100
    assert admin_client.delete(url).status_code == 200
    assert _balance(admin_client, wid) == 5000
    [entry] = admin_client.get(f"/api/cash-purchases/{wid}").get_json()["entries"]
    assert entry["status"] == "rejected" and "Removed from the project" in entry["note"]


def test_the_subtab_lists_each_project_waiting_and_only_the_admin_sees_it(client, admin_client, accounts, accounts_client, manager_client):
    first = project_with_amount(client, admin_client, 100000)
    wid = _cash(admin_client, accounts)
    _expense(accounts_client, first)
    _expense(accounts_client, first, category="Core cutting", amount="300")

    [row] = admin_client.get("/api/projects/expense-approvals").get_json()["projects"]
    assert (row["id"], row["waiting"], row["waiting_total"]) == (first, 2, 1000.0)
    assert admin_client.get("/api/projects").get_json()["can_approve_expenses"] is True
    for who in (accounts_client, manager_client):
        assert who.get("/api/projects/expense-approvals").status_code == 403
        assert who.get("/api/projects").get_json()["can_approve_expenses"] is False

    # Purchase approval keeps to logged purchases, though the person's own cash history still shows these.
    page = admin_client.get("/api/cash-purchases/pending").get_json()
    assert page["pending"] == []
    assert admin_client.get("/api/cash-purchases/accounts").get_json()["pending_purchase_count"] == 0
    assert len(admin_client.get(f"/api/cash-purchases/{wid}").get_json()["entries"]) == 2


def test_the_total_expense_cost_adds_every_kind_and_leaves_out_what_is_waiting(client, admin_client, accounts, accounts_client):
    pid = project_with_amount(client, admin_client, 100000)
    _cash(admin_client, accounts)
    _expense(admin_client, pid, amount="700")
    _commission(admin_client, pid, amount="1000")
    _expense(accounts_client, pid, amount="50")                               # waiting
    body = admin_client.get(f"/api/projects/{pid}").get_json()
    assert body["total_cost"] == 1700 == (body["total_material_cost"] + body["total_wage_expense"] + body["total_fooding_expense"]
                                          + body["total_tally_expense"] + body["total_commission"])


def test_a_managers_expense_waits_and_then_comes_off_their_cash(client, admin_client, manager, manager_client):
    pid = project_with_amount(client, admin_client, 100000)
    wid = _cash(admin_client, manager)
    body = _expense(manager_client, pid).get_json()
    assert body["expenses"] == [] and [(w["material_name"], w["amount"]) for w in body["waiting_expenses"]] == [("Travelling", 700.0)]
    assert _balance(admin_client, wid) == 5000
    entry = _waiting(admin_client)[0]
    assert _decide(manager_client, entry["id"]).status_code == 403                 # only the admin approves
    assert _decide(admin_client, entry["id"]).status_code == 200
    assert _balance(admin_client, wid) == 4300
    assert admin_client.get(f"/api/projects/{pid}").get_json()["total_tally_expense"] == 700
    assert [e for e in _ledger(admin_client) if e["amount"] == 700] == []          # no bank account is touched


def test_log_project_expense_lists_only_running_projects_and_goes_through_the_cash_flow(client, admin_client, manager, manager_client, accounts_client):
    running = project_with_amount(client, admin_client, 100000)
    held = project_with_amount(client, admin_client, 50000)
    assert admin_client.patch(f"/api/projects/{running}", json={"status": "running"}).status_code == 200
    assert admin_client.patch(f"/api/projects/{held}", json={"status": "on_hold"}).status_code == 200
    wid = _cash(admin_client, manager)

    mine = manager_client.get("/api/cash-purchases/me").get_json()
    assert [p["id"] for p in mine["projects"]] == [running]                              # not the one on hold
    assert mine["expense_categories"] == ["Transportation", "Travelling", "Core cutting", "Misc expenses"]
    assert accounts_client.get("/api/cash-purchases/me").status_code in (200, 404)

    res = manager_client.post(f"/api/projects/{running}/tally-expenses", json={"category": "Transportation", "amount": "400", "note": ""})
    assert res.status_code == 201
    logged = [e for e in manager_client.get("/api/cash-purchases/me").get_json()["entries"] if e["project_code"]]
    assert [(e["material_name"], e["amount"], e["status"]) for e in logged] == [("Transportation", 400.0, "pending")]
    assert _balance(admin_client, wid) == 5000                                           # nothing leaves until the admin approves
    assert manager_client.post(f"/api/projects/{running}/tally-expenses", json={"category": "Misc expenses", "amount": "50"}).status_code == 422   # Misc needs a note
