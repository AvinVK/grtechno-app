"""The monthly reports shown on screen (kohal, 2026-12-16) - the same sheets as the Excel file, as text."""

import io
from datetime import date, datetime

import pytest

from app.report_view import CARDS, _text, view
from app.models import PetrolEntry
from app.reports import REPORTS
from test_petrol import check_in, check_out, petrol_user
from test_reports import _seed

openpyxl = pytest.importorskip("openpyxl")

MONTHLY = [key for key, report in REPORTS.items() if not report.get("range")]


@pytest.mark.parametrize("name", MONTHLY)
def test_every_monthly_report_shows_the_sheets_its_excel_file_has(app, admin_client, name):
    _seed(app)
    res = admin_client.get(f"/api/reports/{name}/view?month=2026-11")
    assert res.status_code == 200
    shown = res.get_json()["sheets"]
    book = openpyxl.load_workbook(io.BytesIO(admin_client.get(f"/api/reports/{name}?month=2026-11").data))
    assert [s["name"] for s in shown] == book.sheetnames
    for sheet in shown:
        if sheet["kind"] == "table":
            assert (name, sheet["name"]) in CARDS, "a sheet with no card layout would show the wrong columns"


def test_the_leads_view_has_the_months_figures_and_every_column_of_a_row(app, admin_client):
    _seed(app)
    sheets = {s["name"]: s for s in admin_client.get("/api/reports/leads/view?month=2026-11").get_json()["sheets"]}
    lines = [r for block in sheets["Summary"]["blocks"] for r in block["rows"]]
    assert {"label": "New leads received", "sub": "", "value": "2"} in lines
    assert not [r for r in lines if r["label"] in ("Month", "Generated")]
    won = sheets["Won and lost"]["rows"]
    card = next(c for c in won if c["title"] == "Won Co")
    assert card["value"] == "₹90,000" and "Won" in card["sub"] and "20 Nov 2026" in card["sub"]
    assert ["Work order no.", "WO-1"] in card["fields"] and ["Advance", "₹25,000"] in card["fields"]


def test_a_month_with_nothing_in_it_has_empty_tables(app, admin_client):
    sheets = admin_client.get("/api/reports/leads/view?month=2026-01").get_json()["sheets"]
    assert all(s["rows"] == [] and s["total"] is None for s in sheets if s["kind"] == "table")


def test_figures_are_written_the_indian_way():
    assert _text(12345678.5, "₹") == "₹1,23,45,678.50"
    assert _text(-1500, "₹") == "−₹1,500"
    assert _text(999) == "999"
    assert _text(1204, plain=True) == "1204"
    assert _text(date(2026, 11, 3)) == "3 Nov 2026"
    assert _text(datetime(2026, 11, 3, 9, 5)) == "3 Nov 2026, 09:05"
    assert _text(None) == "" and _text(False) == "No"


def test_a_total_row_and_a_footnote_are_not_counted_as_records():
    rows = [["Employee", "Type", "1", "Present", "Absent", "Hours logged"], ["Asha", "Daily wages", "P", 1, 0, 8], [None], ["P = present"]]
    sheet = view("payroll", [{"name": "Attendance (daily wages)", "rows": rows}], "₹")[0]
    assert [r["title"] for r in sheet["rows"]] == ["Asha"] and sheet["notes"] == ["P = present"]
    assert sheet["rows"][0]["sub"] == "Present 1 · Absent 0 · Hours logged 8"
    rows = [["Employee", "Role", "Monthly salary (₹)", "Salary for month (₹)", "Paid in month (₹)", "Paid to date (₹)", "Owed at month end (₹)"],
            ["Ravi", "Fitter", 20000, 20000, 0, 0, 20000], ["Total", None, 20000, 20000, 0, 0, 20000]]
    sheet = view("payroll", [{"name": "Salaried", "rows": rows}], "₹")[0]
    assert len(sheet["rows"]) == 1 and sheet["total"]["title"] == "Total" and sheet["total"]["value"] == "₹20,000"


def test_only_the_admin_sees_a_report_view(client):
    assert client.get("/api/reports/leads/view").status_code == 403


def test_a_bad_month_or_report_is_refused(admin_client):
    assert admin_client.get("/api/reports/leads/view?month=2026-13").status_code == 422
    assert admin_client.get("/api/reports/inventory/view").status_code == 404
    assert admin_client.get("/api/reports/nothing/view").status_code == 404


def test_a_petrol_ride_and_its_payment_show_on_their_cards(app, admin_client, tmp_path):
    app.config["UPLOAD_DIR"] = tmp_path
    who = petrol_user(app, "Rider Ravi")
    assert check_in(who, "1000").status_code in (200, 201)
    assert check_out(who, "1020").status_code == 200
    entry = PetrolEntry.query.order_by(PetrolEntry.id.desc()).first()
    assert admin_client.post(f"/api/petrol/{entry.id}/approve").status_code == 200
    today = date.today()
    sheets = {s["name"]: s for s in admin_client.get(f"/api/reports/petrol/view?month={today:%Y-%m}").get_json()["sheets"]}
    ride = sheets["Rides"]["rows"][0]
    assert ride["title"] == "Rider Ravi" and ride["value"] == "₹80" and "Km 20" in ride["sub"] and "Approved" in ride["sub"]
    person = sheets["Employees"]["rows"][0]
    assert person["value"] == "₹80" and "Owed now, all time ₹80" in person["sub"]
    assert sheets["Payments"]["rows"] == []
