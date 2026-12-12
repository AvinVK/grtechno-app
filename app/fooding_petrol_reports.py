"""The Fooding and Petrol monthly reports (kohal, 2026-12-12: "i need report of fooding and petrol. follow the same template of other
reports") - one Excel workbook each, picked by month on the Reports page like the Leads, Payroll and Projects reports (see app/reports.py,
where they are registered). Worked out from what is on file every time; nothing is stored.

Fooding: what each employee was credited, what the daily food took, what they spent on other things (and whether the admin approved it - kohal,
2026-12-12), and what is left. Petrol: the rides claimed at the kilometre rate, what the admin approved, what was paid and what is still owed."""

from collections import Counter
from datetime import date
from decimal import Decimal

from .constants import PETROL_RATE_PER_KM
from .extensions import db
from .fooding import _daily_food
from .models import FoodingAccount, PetrolEntry, PetrolPayout, User, Worker, settings_for_client
from .timeutil import to_local, today_local


def _month_bounds(year, month):
    import calendar
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _label(year, month):
    return date(year, month, 1).strftime("%B %Y")


def _in(day, first, last):
    return day is not None and first <= day <= last


def _local_day(stamp):
    return to_local(stamp).date() if stamp is not None else None


def _name(code):
    user = db.session.get(User, code) if code else None
    return user.name if user else ""


def _sheet(name, header, body, **kw):
    return {"name": name, "freeze": 1, "bold_rows": {0}, "filter": True, "rows": [header] + body, **kw}


def _summary(rows, titles):
    return {"name": "Summary", "rows": rows, "bold_rows": {i for i, r in enumerate(rows) if r[0] in titles}}


# ---------- Fooding ----------

STATUS = {"approved": "Approved", "pending": "Waiting for approval", "rejected": "Rejected", "cancelled": "Withdrawn"}


def fooding_report(year, month):
    cur = settings_for_client()["currency"]
    label = _label(year, month)
    first, last = _month_bounds(year, month)
    today = today_local()
    accounts = (FoodingAccount.query.join(Worker, FoodingAccount.worker_id == Worker.id).order_by(Worker.name).all())

    per_person, credits, expenses, food_rows = [], [], [], []
    by_account = Counter()
    for acct in accounts:
        acct.settle(today)                                   # the balance as of today - in memory only, never saved from a download
        name = acct.worker.name
        approved = [e for e in acct.entries if e.status == "approved" and acct.counts(e.entry_date)]
        spent_all = sum((e.amount for e in approved if e.kind == "expense"), Decimal("0"))
        food = [d for d in _daily_food(acct, max(acct.deducted_total - spent_all, Decimal("0"))) if d["date"] and _in(date.fromisoformat(d["date"]), first, last)]
        got = [e for e in approved if e.kind == "allot" and _in(e.entry_date, first, last)]
        spent = [e for e in approved if e.kind == "expense" and _in(e.entry_date, first, last)]
        month_entries = [e for e in acct.entries if e.kind == "expense" and _in(e.entry_date, first, last)]
        waiting = sum((e.amount for e in acct.entries if e.kind == "expense" and e.status == "pending"), Decimal("0"))

        for e in sorted(got, key=lambda e: (e.entry_date, e.id)):
            credits.append([e.entry_date, name, float(e.amount), e.payment_mode, "Automatic top-up" if e.is_auto else (e.created_by.name if e.created_by else ""),
                            _name(e.decided_by_code), to_local(e.decided_at) if e.decided_at else None])
            by_account[e.payment_mode or "(not set)"] += float(e.amount)
        for e in sorted(month_entries, key=lambda e: (e.entry_date, e.id)):
            expenses.append([e.entry_date, name, e.purpose, float(e.amount), STATUS.get(e.status, e.status),
                             e.created_by.name if e.created_by else "", to_local(e.created_at), _name(e.decided_by_code),
                             to_local(e.decided_at) if e.decided_at else None])
        for d in sorted(food, key=lambda d: d["date"]):
            food_rows.append([date.fromisoformat(d["date"]), name, d["amount"], "Estimated" if d["estimated"] else "Recorded"])

        per_person.append([name, "Paused" if acct.is_paused else "On fooding", float(sum((e.amount for e in got), Decimal("0"))),
                           round(sum(d["amount"] for d in food), 2), float(sum((e.amount for e in spent), Decimal("0"))),
                           float(acct.remaining), float(waiting)])

    totals = [round(sum(r[i] for r in per_person), 2) for i in (2, 3, 4, 5, 6)]
    rejected = [r for r in expenses if r[4] == "Rejected"]
    summary = [
        ["Fooding report", None], ["Month", label], ["Generated", today], [None, None],
        ["Employees with a fooding balance", len(per_person)],
        [f"Credited in {label} ({cur})", totals[0]],
        [f"Daily food taken in {label} ({cur})", totals[1]],
        [f"Spent on other things in {label}, approved ({cur})", totals[2]],
        [f"Balance now, all employees ({cur})", totals[3]],
        ["Employees below zero now", sum(1 for r in per_person if r[5] < 0)],
        [None, None],
        ["Expenses logged by employees", None],
        ["Logged in the month", len(expenses)],
        ["Approved", sum(1 for r in expenses if r[4] == "Approved")],
        ["Rejected", len(rejected)],
        [f"Rejected amount ({cur})", round(sum(r[3] for r in rejected), 2)],
        [f"Waiting for approval now ({cur})", totals[4]],
        [None, None],
        [f"Credited in {label}, by account", None], ["Account", cur]]
    summary += [[k, round(v, 2)] for k, v in sorted(by_account.items())] or [["(nothing credited)", 0]]
    summary += [["Total credited", round(sum(by_account.values()), 2)]]
    titles = {"Fooding report", "Expenses logged by employees", f"Credited in {label}, by account", "Account", "Total credited"}
    total_row = ["Total", None] + totals[:4] + [totals[4]]
    return [
        _summary(summary, titles),
        {"name": "Employees", "freeze": 1, "bold_rows": {0, len(per_person) + 1}, "rows": [
            ["Employee", "Daily food", f"Credited ({cur})", f"Daily food ({cur})", f"Spent, approved ({cur})", f"Balance now ({cur})",
             f"Expenses waiting ({cur})"]] + per_person + [total_row]},
        _sheet("Credits", ["Date", "Employee", f"Amount ({cur})", "Account", "Asked by", "Approved by", "Approved on"], credits),
        _sheet("Expenses", ["Date", "Employee", "What it was for", f"Amount ({cur})", "Status", "Logged by", "Logged on", "Decided by", "Decided on"], expenses),
        _sheet("Daily food", ["Date", "Employee", f"Amount ({cur})", "Recorded or estimated"], food_rows),
    ]


# ---------- Petrol ----------

PETROL_STATUS = {"approved": "Approved", "pending": "Waiting for approval", "rejected": "Rejected"}


def petrol_report(year, month):
    cur = settings_for_client()["currency"]
    label = _label(year, month)
    first, last = _month_bounds(year, month)
    today = today_local()

    done = PetrolEntry.query.filter(PetrolEntry.out_reading.isnot(None)).all()           # a ride is claimed once checked out
    payouts = PetrolPayout.query.all()
    month_rides = sorted((e for e in done if _in(e.work_date, first, last)), key=lambda e: (e.work_date, e.user.name if e.user else "", e.id))

    # What each person has been paid in all (for what is still owed), and what was paid in this month.
    paid_all, paid_rows = Counter(), []
    for e in done:
        if e.cash_status == "paid":
            paid_all[e.user_code] += e.amount or Decimal("0")
            day = _local_day(e.cash_decided_at) or e.work_date
            if _in(day, first, last):
                paid_rows.append([to_local(e.cash_decided_at) if e.cash_decided_at else e.work_date, e.user.name if e.user else "", float(e.amount or 0),
                                  e.cash_mode, f"Ride of {e.work_date.strftime('%d %b %Y')}", _name(e.cash_decided_by_code)])
    for o in payouts:
        if o.status == "paid":
            paid_all[o.user_code] += o.amount_paid or Decimal("0")
            if _in(_local_day(o.decided_at), first, last):
                paid_rows.append([to_local(o.decided_at), o.user.name if o.user else "", float(o.amount_paid or 0), o.payment_account,
                                  "Petrol payment", _name(o.decided_by_code)])
    paid_rows.sort(key=lambda r: (str(r[0]), r[1]))

    people = {}
    for e in done:
        people.setdefault(e.user_code, e.user.name if e.user else e.user_code)
    for o in payouts:
        people.setdefault(o.user_code, o.user.name if o.user else o.user_code)
    per_person = []
    for code, name in sorted(people.items(), key=lambda kv: kv[1]):
        mine = [e for e in month_rides if e.user_code == code]
        ok = [e for e in mine if e.status == "approved"]
        approved_all = sum((e.amount or Decimal("0") for e in done if e.user_code == code and e.status == "approved"), Decimal("0"))
        paid_month = sum(r[2] for r in paid_rows if r[1] == name)
        if not mine and not paid_month and approved_all == paid_all[code]:
            continue                                         # nothing this month and nothing owed either way
        per_person.append([name, len(ok), sum(e.km for e in ok), float(sum((e.amount for e in ok), Decimal("0"))),
                           float(sum((e.amount for e in mine if e.status == "pending"), Decimal("0"))),
                           sum(1 for e in mine if e.status == "rejected"), round(paid_month, 2), float(approved_all - paid_all[code])])

    total = lambda i: round(sum(r[i] for r in per_person), 2)
    by_account = Counter()
    for r in paid_rows:
        by_account[r[3] or "(not set)"] += r[2]
    summary = [
        ["Petrol report", None], ["Month", label], ["Generated", today], [f"Rate per km ({cur})", PETROL_RATE_PER_KM], [None, None],
        ["Rides approved", total(1)], ["Kilometres approved", total(2)],
        [f"Petrol approved in {label} ({cur})", total(3)],
        [f"Waiting for approval ({cur})", total(4)],
        ["Rides rejected", total(5)],
        [f"Paid out in {label} ({cur})", total(6)],
        [f"Still owed to employees, all time ({cur})", total(7)],
        [None, None],
        [f"Paid out in {label}, by account", None], ["Account", cur]]
    summary += [[k, round(v, 2)] for k, v in sorted(by_account.items())] or [["(nothing paid)", 0]]
    summary += [["Total paid out", round(sum(by_account.values()), 2)]]
    titles = {"Petrol report", f"Paid out in {label}, by account", "Account", "Total paid out"}
    total_row = ["Total", total(1), total(2), total(3), total(4), total(5), total(6), total(7)]
    rides = [[e.work_date, e.user.name if e.user else "", e.attendance.project.title if e.attendance and e.attendance.project else "",
              e.in_reading, e.out_reading, e.km, float(e.amount), PETROL_STATUS.get(e.status, e.status),
              e.approved_by.name if e.approved_by else "", to_local(e.approved_at) if e.approved_at else None] for e in month_rides]
    return [
        _summary(summary, titles),
        {"name": "Employees", "freeze": 1, "bold_rows": {0, len(per_person) + 1}, "rows": [
            ["Employee", "Rides approved", "Km approved", f"Approved ({cur})", f"Waiting ({cur})", "Rides rejected", f"Paid in month ({cur})",
             f"Owed now, all time ({cur})"]] + per_person + [total_row]},
        _sheet("Rides", ["Date", "Employee", "Project", "Start reading", "End reading", "Km", f"Amount ({cur})", "Status", "Decided by", "Decided on"], rides),
        _sheet("Payments", ["Paid on", "Employee", f"Amount ({cur})", "Account", "For", "Paid by"], paid_rows),
    ]
