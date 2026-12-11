"""Timestamps on money entries (kohal, 2026-12-11: "i want timestamps like hh:mm:ss for every account transaction. also in reports just like how
bank statements have", and for past entries too). Each Accounts / Transactions entry carries the local time it was entered ("time"), and the day
it was entered when that was later than its own date ("entered"). See app/accounts.py."""

import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal

from conftest import win_lead

from app.extensions import db
from app.models import Activity, AdminPurchase, Lead, Project
from app.timeutil import to_local, today_local

TIME = re.compile(r"\d\d:\d\d:\d\d")


def _won(client, admin_client):
    lead = client.post("/api/leads", json={"company": "Patni automobile", "contact_name": "Mahesh", "phone": "9800000001",
                                           "service": "Sprinklers setup", "est_value": 1000000}).get_json()
    win_lead(client, admin_client, lead["id"])                  # advance Rs 1,00,000 into GR BB, dated 2026-09-23
    return db.session.get(Lead, lead["id"]), Project.query.one()


def _entries(admin_client, name="GR BB"):
    return admin_client.get("/api/accounts/detail", query_string={"name": name}).get_json()["entries"]


def test_an_advance_shows_the_time_it_was_entered_and_its_project_keeps_it(client, admin_client):
    lead, project = _won(client, admin_client)
    assert lead.advance_recorded_at is not None and project.payments[0].recorded_at == lead.advance_recorded_at
    [e] = _entries(admin_client)
    assert e["reason"] == "Project payment" and e["time"] == to_local(lead.advance_recorded_at).strftime("%H:%M:%S")
    assert e["entered"] == today_local().isoformat()            # dated 23 Sep, typed in today


def test_saving_a_schedule_again_keeps_each_payments_time(client, admin_client):
    _lead, project = _won(client, admin_client)
    project.payments[0].recorded_at = datetime(2026, 9, 23, 6, 0, 0)        # 11:30:00 in India
    db.session.commit()
    advance = {"label": "Advance", "amount": 100000, "mode": "GR BB", "paid_date": "2026-09-23", "due_date": "2026-09-23"}
    second = {"label": "On delivery", "amount": 50000, "mode": "GR BB", "paid_date": "2026-09-23"}
    later = {"label": "On completion", "amount": 50000}
    url = f"/api/projects/{project.id}"
    assert admin_client.patch(url, json={"payments": [advance, second, later]}).status_code == 200
    first, delivery, completion = sorted(Project.query.one().payments, key=lambda p: p.position)
    assert first.recorded_at == datetime(2026, 9, 23, 6, 0, 0)          # unchanged, so the time it had
    assert delivery.recorded_at is not None and completion.recorded_at is None

    entries = _entries(admin_client)
    assert [(e["detail"].split(" · ")[1], e["entered"]) for e in entries] == [
        ("On delivery", today_local().isoformat()), ("Advance", None)]          # within the day, the later-entered first
    assert entries[1]["time"] == "11:30:00"

    advance["amount"] = 90000                                       # a changed payment is stamped again
    admin_client.patch(url, json={"payments": [advance, second, later]})
    assert sorted(Project.query.one().payments, key=lambda p: p.position)[0].recorded_at != datetime(2026, 9, 23, 6, 0, 0)


def test_an_older_advance_takes_its_time_from_the_leads_history(client, admin_client):
    lead, project = _won(client, admin_client)
    lead.advance_recorded_at = None                                 # as it was before times were kept
    project.payments[0].recorded_at = None
    logged = Activity.query.filter(Activity.lead_id == lead.id, Activity.text.like("%Work order & advance")).one()
    logged.created_at = datetime(2026, 9, 23, 4, 15, 30)            # the work order and advance were filled in at 09:45:30
    db.session.commit()
    [e] = _entries(admin_client)
    assert (e["reason"], e["time"], e["entered"]) == ("Project payment", "09:45:30", None)

    db.session.delete(logged)                                       # no history line: entered when it was won
    lead.closed_at = datetime(2026, 9, 24, 12, 0, 0)
    db.session.commit()
    assert _entries(admin_client)[0]["time"] == "17:30:00"
    assert lead.advance_recorded_at is None and project.payments[0].recorded_at is None     # worked out, never written back


def test_an_entry_with_no_time_kept_still_shows(admin_client):
    from app.models import Client, ProjectPayment
    c = Client(name="Ravi Traders", address="x")
    p = Project(client=c, title="Shop", status="running")
    db.session.add_all([c, p])
    db.session.flush()
    p.payments.append(ProjectPayment(label="Part", amount=Decimal("10"), mode="GR BB", paid_date=date(2026, 10, 2), position=2))
    db.session.commit()
    [e] = _entries(admin_client)
    assert e["time"] is None and e["entered"] is None and e["date"] == "2026-10-02"


def _buy(at, supplier):
    from app.models import User
    db.session.add(AdminPurchase(category="other", expense_head="Misc expenses", material_name="Tea", supplier=supplier, amount=Decimal("100"), gst_amount=Decimal("0"),
                                 payment_account="CASH", entry_date=date(2026, 10, 5), created_at=at, created_by_code=User.query.first().code))


def test_the_report_lists_a_day_in_time_order_with_a_time_column(admin_client):
    _buy(datetime(2026, 10, 5, 9, 0, 0), "Late shop")               # 14:30:00
    _buy(datetime(2026, 10, 5, 3, 0, 0), "Early shop")              # 08:30:00
    _buy(datetime(2026, 10, 7, 3, 0, 0), "Typed in later")          # dated the 5th, entered on the 7th
    db.session.commit()
    rng = {"from": "2026-10-01", "to": "2026-10-31"}
    day = admin_client.get("/api/reports/transactions/view", query_string=rng).get_json()["days"][0]
    assert [(e["party"], e["time"]) for e in day["entries"]] == [
        ("Early shop", "08:30:00"), ("Late shop", "14:30:00"), ("Typed in later", "08:30:00")]
    assert [e["party"] for e in _entries(admin_client, "CASH")] == ["Typed in later", "Late shop", "Early shop"]

    zf = zipfile.ZipFile(io.BytesIO(admin_client.get("/api/reports/transactions", query_string=rng).data))
    text = " ".join(zf.read(n).decode() for n in zf.namelist() if n.startswith("xl/") and n.endswith(".xml"))
    assert "Time" in text and "08:30:00" in text and "07 Oct, 08:30:00" in text
    pdf = admin_client.get("/api/reports/transactions", query_string={**rng, "format": "pdf"}).data
    assert b"14:30:00" in pdf and b"07 Oct, 08:30:00" in pdf
