"""No payment can take an account below zero, and the admin sees what an account holds under every account picker (kohal, 2026-12-11:
"whenever an account is chosen for any payment throughout the app, it should show the current balance of the chosen account. And also, the
payment amount should always be [no more than] the current amount. bank can never go in negative balance"). See accounts.spend_error.

The rest of the suite runs with the rule off (tests/conftest.py) - its tests pay out of accounts they never funded; here it is on."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import g

from app.accounts import spend_error
from app.extensions import db
from app.models import Client, Project, ProjectPayment, Worker


@pytest.fixture(autouse=True)
def _limit_on(app):
    app.config["ACCOUNT_BALANCE_LIMIT"] = True


def _fund(account, amount, day=date(2026, 10, 2)):
    c = Client(name="Ravi Traders", address="x")
    p = Project(client=c, title="Shop fit-out", status="running")
    db.session.add_all([c, p])
    db.session.flush()
    p.payments.append(ProjectPayment(label="Advance", amount=Decimal(amount), mode=account, paid_date=day, position=1))
    db.session.commit()


def _buy(client, amount, account="GR BB", day="2026-10-05"):
    return client.post("/api/admin-purchases", json={"category": "other", "expense_head": "Office expenses", "material_name": "Fuel",
                                                     "amount": amount, "payment_account": account, "entry_date": day})


def test_the_admin_sees_each_accounts_balance_and_no_one_else_does(admin_client, manager_client):
    _fund("GR BB", "5000")
    admin_client.put("/api/accounts/opening", json={"name": "CASH", "amount": "700", "as_of": "2026-10-01"})
    balances = admin_client.get("/api/accounts/balances").get_json()["balances"]
    assert balances["GR BB"] == 5000.0 and balances["CASH"] == 700.0 and balances["GR BOB"] == 0.0     # the opening amount counts
    assert manager_client.get("/api/accounts/balances").status_code == 403


def test_a_payment_can_use_up_the_balance_but_never_go_past_it(admin_client):
    _fund("GR BB", "5000")
    res = _buy(admin_client, "6000")
    assert res.status_code == 422 and res.get_json()["fields"]["amount"] == "GR BB has only ₹5,000"
    assert _buy(admin_client, "5000").status_code == 201                    # exactly what it holds is fine
    assert _buy(admin_client, "1").get_json()["fields"]["amount"] == "There is no money in GR BB"
    assert admin_client.get("/api/accounts/balances").get_json()["balances"]["GR BB"] == 0.0


def test_the_opening_balance_counts_and_an_entry_before_it_is_not_held_to_it(admin_client):
    admin_client.put("/api/accounts/opening", json={"name": "CASH", "amount": "10000", "as_of": "2026-10-01"})
    assert _buy(admin_client, "8000", "CASH", "2026-10-05").status_code == 201
    assert _buy(admin_client, "3000", "CASH", "2026-10-06").status_code == 422
    assert _buy(admin_client, "3000", "CASH", "2026-09-20").status_code == 201      # before the opening day: not part of the balance


def test_salary_paid_out_is_held_to_the_account_but_a_resave_is_not(admin_client):
    _fund("GR BB", "5000")
    w = Worker(name="Rashmi", employment_type="salaried")
    db.session.add(w)
    db.session.commit()
    url = f"/api/workforce/{w.id}"
    october = {"label": "October salary", "amount": 4000, "mode": "GR BB", "paid_date": "2026-10-31"}
    assert admin_client.patch(url, json={"payments": [october]}).status_code == 200
    assert admin_client.patch(url, json={"payments": [october, {"label": "November salary", "amount": 4000}]}).status_code == 200   # nothing new paid

    res = admin_client.patch(url, json={"payments": [october, {"label": "November salary", "amount": 2000, "mode": "GR BB", "paid_date": "2026-11-30"}]})
    assert res.status_code == 422 and res.get_json()["fields"]["payments"] == "GR BB has only ₹1,000"
    october["amount"] = 5000                                                # an edit gives back what it took first: 1,000 + 4,000
    assert admin_client.patch(url, json={"payments": [october]}).status_code == 200
    assert admin_client.get("/api/accounts/balances").get_json()["balances"]["GR BB"] == 0.0


def test_someone_other_than_the_admin_is_not_told_the_balance(app):
    _fund("GR BB", "5000")
    with app.test_request_context():
        g.user = SimpleNamespace(is_admin=False)
        assert spend_error("GR BB", Decimal("6000")) == "Not enough in GR BB for this payment"
        g.user = SimpleNamespace(is_admin=True)
        assert spend_error("GR BB", Decimal("6000")) == "GR BB has only ₹5,000"
        assert spend_error("GR BB", Decimal("6000"), freed=Decimal("1000")) is None          # an edit of a 1,000 payment
        assert spend_error("Cash", Decimal("6000")) is None                                   # an older mode is not an account
        assert spend_error("GR BB", Decimal("0")) is None


def test_other_payments_are_held_to_the_account_too(admin_client):
    _fund("GR BB", "1000")
    sid = admin_client.post("/api/inventory/suppliers", json={"name": "Tirupati Steel"}).get_json()
    sid = (sid.get("supplier") or sid)["id"]
    res = admin_client.post(f"/api/inventory/suppliers/{sid}/payments", json={"amount": "1500", "payment_account": "GR BB", "mode": "Cash",
                                                                            "confirm_advance": True})
    assert res.status_code == 422 and res.get_json()["fields"]["amount"] == "GR BB has only ₹1,000"


def test_an_admin_material_purchase_is_counted_once_in_the_transactions_report(admin_client):
    _fund("GR BB", "100000")
    assert admin_client.post("/api/admin-purchases", json={"category": "material", "material_name": "Armoured Cable", "quantity": "10", "unit": "Meter",
                                                           "amount": "690", "gst_percent": "18", "payment_account": "GR BB",
                                                           "entry_date": "2026-10-05"}).status_code == 201
    days = admin_client.get("/api/reports/transactions/view", query_string={"from": "2026-10-01", "to": "2026-10-31"}).get_json()["days"]
    spent = [(e["reason"], e["account"], e["amount"]) for d in days for e in d["entries"] if e["kind"] == "debit"]
    assert spent == [("Material purchase", "GR BB", 814.2)]                # not again as "Inventory purchase" with no account
