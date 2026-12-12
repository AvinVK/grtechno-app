"""The Fooding and Petrol monthly reports (kohal, 2026-12-12: "i need report of fooding and petrol. follow the same template of other
reports") - see app/fooding_petrol_reports.py. Read back with openpyxl, independently of the writer."""

import io
from datetime import date

import pytest

from app.extensions import db
from app.models import FoodingAccount, FoodingEntry, PetrolEntry, PetrolPayout, Worker
from conftest import make_user, signed_in
from test_petrol import check_in, check_out, petrol_user

openpyxl = pytest.importorskip("openpyxl")


@pytest.fixture(autouse=True)
def _own_upload_dir(app, tmp_path):
    app.config["UPLOAD_DIR"] = tmp_path


def _book(client, name, month):
    res = client.get(f"/api/reports/{name}", query_string={"month": month})
    assert res.status_code == 200 and "spreadsheetml" in res.mimetype
    return openpyxl.load_workbook(io.BytesIO(res.data), data_only=True)


def _rows(wb, sheet):
    return [list(r) for r in wb[sheet].iter_rows(values_only=True)]


def test_both_reports_are_listed_on_the_reports_page_and_only_for_the_admin(admin_client, manager_client):
    keys = [r["key"] for r in admin_client.get("/api/reports").get_json()["reports"]]
    assert "fooding" in keys and "petrol" in keys
    assert manager_client.get("/api/reports/fooding").status_code == 403
    assert manager_client.get("/api/reports/petrol").status_code == 403


def test_the_fooding_report_shows_credits_daily_food_and_every_expense_with_its_status(app, admin_client):
    worker = Worker(name="Deepak Daily", category="manpower", employment_type="daily_wages", fooding_opt_in=True)
    db.session.add(worker)
    db.session.flush()
    account = FoodingAccount(worker_id=worker.id, allotted_total=1500, deducted_total=700, anchor_date=date.today(), opening_date=None)
    db.session.add(account)
    db.session.flush()
    boss = make_user("Boss Admin", is_admin=True)
    db.session.add_all([
        FoodingEntry(account=account, kind="allot", amount=1500, payment_mode="GR BB", status="approved", entry_date=date(2026, 11, 3),
                     created_by_code=boss.code, decided_by_code=boss.code),
        FoodingEntry(account=account, kind="expense", amount=300, payment_mode="Fooding balance", purpose="Bus to site", status="approved",
                     entry_date=date(2026, 11, 10), created_by_code=boss.code, decided_by_code=boss.code),
        FoodingEntry(account=account, kind="expense", amount=400, payment_mode="Fooding balance", purpose="Movie", status="rejected",
                     entry_date=date(2026, 11, 12), created_by_code=boss.code, decided_by_code=boss.code),
        FoodingEntry(account=account, kind="expense", amount=100, payment_mode="Fooding balance", purpose="Tea", status="approved",
                     entry_date=date(2026, 10, 12), created_by_code=boss.code),                       # another month
    ])
    db.session.commit()

    wb = _book(admin_client, "fooding", "2026-11")
    assert wb.sheetnames == ["Summary", "Employees", "Credits", "Expenses", "Daily food"]
    credits = _rows(wb, "Credits")
    assert [(r[1], r[2], r[3]) for r in credits[1:]] == [("Deepak Daily", 1500.0, "GR BB")]
    expenses = _rows(wb, "Expenses")
    assert [(r[1], r[2], r[3], r[4]) for r in expenses[1:]] == [("Deepak Daily", "Bus to site", 300.0, "Approved"), ("Deepak Daily", "Movie", 400.0, "Rejected")]
    summary = {r[0]: r[1] for r in _rows(wb, "Summary") if r[0]}
    assert summary["Rejected"] == 1 and summary["Approved"] == 1
    people = _rows(wb, "Employees")
    assert people[1][0] == "Deepak Daily" and people[1][2] == 1500.0 and people[1][4] == 300.0        # credited, spent (approved only)


def test_the_petrol_report_shows_rides_approvals_payments_and_what_is_owed(app, admin_client):
    who = petrol_user(app, "Rider Ravi")
    assert check_in(who, "1000").status_code in (200, 201)
    assert check_out(who, "1020").status_code == 200
    entry = PetrolEntry.query.order_by(PetrolEntry.id.desc()).first()
    assert admin_client.post(f"/api/petrol/{entry.id}/approve").status_code == 200       # 20 km at the rate
    today = date.today()
    month = f"{today.year}-{today.month:02d}"
    admin_user = signed_in(app, make_user("Pay Admin", is_admin=True))
    assert who.post("/api/petrol/payouts", json={"amount": "30"}).status_code == 201
    payout = PetrolPayout.query.order_by(PetrolPayout.id.desc()).first()
    assert admin_user.post(f"/api/petrol/payouts/{payout.id}/approve", json={"amount": "30", "payment_mode": "GR BB"}).status_code == 200

    wb = _book(admin_client, "petrol", month)
    assert wb.sheetnames == ["Summary", "Employees", "Rides", "Payments"]
    rides = _rows(wb, "Rides")
    assert [(r[1], r[3], r[4], r[5], r[6], r[7]) for r in rides[1:]] == [("Rider Ravi", 1000, 1020, 20, 80.0, "Approved")]
    pays = _rows(wb, "Payments")
    assert [(r[1], r[2], r[3], r[4]) for r in pays[1:]] == [("Rider Ravi", 30.0, "GR BB", "Petrol payment")]
    people = _rows(wb, "Employees")
    assert people[1][:8] == ["Rider Ravi", 1, 20, 80.0, 0.0, 0, 30.0, 50.0]                 # 80 approved, 30 paid: 50 still owed
    assert _rows(wb, "Summary")[3][1] == 4                                                    # the rate per km


# ---------- the Expenses report, by type (kohal, 2026-12-12: "i need report of these heads as well") ----------

def test_the_expenses_report_totals_each_type_and_can_be_narrowed_to_one(admin_client):
    def buy(head, amount, day, name="Item"):
        res = admin_client.post("/api/admin-purchases", json={"category": "other", "expense_head": head, "material_name": name, "amount": amount,
                                                              "payment_account": "GR BB", "entry_date": day})
        assert res.status_code == 201, res.get_json()
    buy("Office expenses", "500", "2026-11-03", "Tea")
    buy("Office expenses", "250", "2026-11-09", "Paper")
    buy("Bank EMI", "12000", "2026-11-05", "Loan")
    buy("Bank EMI", "999", "2026-10-05", "Last month")                 # another month

    wb = _book(admin_client, "expenses", "2026-11")
    assert wb.sheetnames == ["Summary", "Expenses"]
    summary = {r[0]: r[1:] for r in _rows(wb, "Summary") if r[0]}
    assert summary["Office expenses"] == [2, 750.0] and summary["Bank EMI"] == [1, 12000.0] and summary["Travelling expenses"] == [0, 0]
    assert summary["Total"] == [3, 12750.0]
    detail = _rows(wb, "Expenses")[1:]
    assert [(r[1], r[2], r[4]) for r in detail] == [("Office expenses", "Tea", 500.0), ("Office expenses", "Paper", 250.0), ("Bank EMI", "Loan", 12000.0)]

    only = admin_client.get("/api/reports/expenses", query_string={"month": "2026-11", "head": "Bank EMI"})
    wb = openpyxl.load_workbook(io.BytesIO(only.data), data_only=True)
    assert [r[2] for r in _rows(wb, "Expenses")[1:]] == ["Loan"]
    assert admin_client.get("/api/reports/expenses", query_string={"month": "2026-11", "head": "Nonsense"}).status_code == 422
