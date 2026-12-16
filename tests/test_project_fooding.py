"""A project's fooding, from attendance (kohal, 2026-12-16): the daily amount for each day a daily-wage worker with fooding on was there,
and only the first project of the day when there were two."""

import io
from datetime import date, datetime
from decimal import Decimal

from openpyxl import load_workbook

from app.extensions import db
from app.models import Attendance, Client, Project, Worker, WorkerAttendance
from conftest import make_user


def _seed(app):
    """October 2026. Deepak (app and WhatsApp days): the 5th at Plant A; the 6th at Plant B first (09:00) then Plant A (15:00); the 7th at
    both sources for Plant A; the 8th a WhatsApp day at Plant A with no time and an app check-in at Plant B, so the timed one is first.
    Ravi has fooding off. Sita has one WhatsApp day at Plant B."""
    with app.app_context():
        client = Client(name="Acme")
        a, b = Project(client=client, title="Plant A", status="running"), Project(client=client, title="Plant B", status="running")
        user = make_user("Deepak App User")
        deepak = Worker(name="Deepak Daily", category="manpower", employment_type="daily_wages", wage_amount=Decimal("500"),
                        user_code=user.code, fooding_opt_in=True)
        ravi = Worker(name="Ravi NoFood", category="manpower", employment_type="daily_wages", wage_amount=Decimal("500"), fooding_opt_in=False)
        sita = Worker(name="Sita Daily", category="manpower", employment_type="daily_wages", fooding_opt_in=True)
        db.session.add_all([client, a, b, deepak, ravi, sita])
        db.session.flush()

        def app_day(project, day, utc_hour, status="approved"):
            db.session.add(Attendance(user_code=user.code, work_date=date(2026, 10, day), project_id=project.id, status=status,
                                      check_in_at=datetime(2026, 10, day, utc_hour, 0)))

        def wa_day(worker, project, day, hour=None):
            db.session.add(WorkerAttendance(worker=worker, work_date=date(2026, 10, day), project_id=project.id,
                                            check_in_at=datetime(2026, 10, day, hour, 0) if hour is not None else None))

        app_day(a, 5, 4)
        app_day(a, 6, 10)                      # 15:30 local
        app_day(b, 6, 4)                       # 09:30 local - first
        app_day(a, 7, 4)
        wa_day(deepak, a, 7, 10)
        app_day(a, 9, 4, status="pending")     # not approved: not a day yet
        wa_day(ravi, a, 5, 9)
        wa_day(deepak, a, 8)
        app_day(b, 8, 4)
        wa_day(sita, b, 8, 14)
        db.session.commit()
        return a.id, b.id


def _food(client, pid):
    body = client.get(f"/api/projects/{pid}").get_json()
    return {r["worker_name"]: (r["days"], r["amount"]) for r in body["fooding_expenses"]}, body["total_fooding_expense"]


def test_each_day_is_counted_once_for_the_first_project_checked_into(app, admin_client):
    a, b = _seed(app)
    assert _food(admin_client, a) == ({"Deepak Daily": (2, 400.0)}, 400.0)                  # the 5th and 7th
    assert _food(admin_client, b) == ({"Deepak Daily": (2, 400.0), "Sita Daily": (1, 200.0)}, 600.0)


def test_a_days_wage_also_goes_only_to_the_first_project(app, admin_client):
    """kohal, 2026-12-16: "it should go only towards the first project attendance"."""
    a, b = _seed(app)
    wages = lambda pid: {r["worker_name"]: (r["days"], r["amount"]) for r in admin_client.get(f"/api/projects/{pid}").get_json()["wage_expenses"]}
    assert wages(a) == {"Deepak Daily": (2, 1000.0), "Ravi NoFood": (1, 500.0)}
    assert wages(b) == {"Deepak Daily": (2, 1000.0)}                  # the 6th and 8th; Sita has no wage set
    book = load_workbook(io.BytesIO(admin_client.get("/api/reports/projects?month=2026-10").data), data_only=True)
    rows = list(book["Summary"].iter_rows(values_only=True))
    col = next(r for r in rows if r[0] == "Project").index("Daily wages in October 2026 (₹)")
    assert {r[1]: r[col] for r in rows if r[1] in ("Plant A", "Plant B")} == {"Plant A": 1500, "Plant B": 1000}
    there = {(r[1], r[2]): (r[4], r[7]) for r in book["Attendance"].iter_rows(min_row=2, values_only=True)}
    assert there[("Plant A", "Deepak Daily")] == (4, 1000)            # there on four days, paid by this project for two


def test_the_projects_report_carries_the_same_fooding(app, admin_client):
    _seed(app)
    wb = load_workbook(io.BytesIO(admin_client.get("/api/reports/projects?month=2026-10").data), data_only=True)
    rows = list(wb["Summary"].iter_rows(values_only=True))
    header = next(r for r in rows if r[0] == "Project")
    col = header.index("Fooding in October 2026 (₹)")
    by_title = {r[1]: r[col] for r in rows if r[1] in ("Plant A", "Plant B")}
    assert by_title == {"Plant A": 400, "Plant B": 600}
    food = [(r[1], r[4], r[6]) for r in wb["Expenses"].iter_rows(min_row=2, values_only=True) if r[3] == "Fooding"]
    assert sorted(food) == [("Plant A", "Deepak Daily", 400), ("Plant B", "Deepak Daily", 400), ("Plant B", "Sita Daily", 200)]
    quiet = load_workbook(io.BytesIO(admin_client.get("/api/reports/projects?month=2026-09").data), data_only=True)
    assert not [r for r in quiet["Expenses"].iter_rows(min_row=2, values_only=True) if r[3] == "Fooding"]
