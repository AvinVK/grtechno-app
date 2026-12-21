"""The Expenses monthly report, by expense type (kohal, 2026-12-12: "i need report of these heads as well" - the types an admin purchase is
filed under: Office expenses, Travelling expenses, Bank EMI and so on, constants.EXPENSE_HEADS). Same template as the other monthly reports
(app/reports.py registers it): pick a month, and optionally one type, and download one Excel file rebuilt from the live records.

What the admin paid out of an account as an "other expense" is here, and (kohal, 2026-12-21: "give purchased by filter ... from employees to whom cash
is assigned") what an employee bought with the cash they were given, once approved. A material purchase is stock, and has its own Inventory report;
an employee's project expense or commission is on the Projects report. An employee's purchase has no expense type (only the admin picks one), so it
sits under "(no type)" and drops out when one type is chosen."""

import calendar
from collections import Counter
from datetime import date
from decimal import Decimal

from .constants import EXPENSE_HEADS
from .extensions import db
from .models import AdminPurchase, CashAccount, CashPurchase, Worker, settings_for_client
from .timeutil import to_local, today_local

NO_TYPE = "(no type)"                  # an older expense filed before the type was asked for
HEAD_OPTIONS = [{"value": "all", "label": "All types"}] + [{"value": h, "label": h} for h in EXPENSE_HEADS]
ADMIN = "Admin"                          # who bought what was paid straight from a bank account


def buyer_options():
    """Purchased by: everyone, the admin, or one of the employees who has been given cash."""
    people = (db.session.query(Worker.id, Worker.name).join(CashAccount, CashAccount.worker_id == Worker.id).order_by(db.func.lower(Worker.name)).all())
    return ([{"value": "all", "label": "Everyone"}, {"value": "admin", "label": "Admin (paid from an account)"}]
            + [{"value": f"worker-{wid}", "label": name} for wid, name in people])


def expenses_report(year, month, head="all", buyer="all"):
    cur = settings_for_client()["currency"]
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    label = first.strftime("%B %Y")
    admin_rows = [] if buyer.startswith("worker-") else (
        AdminPurchase.query.filter(AdminPurchase.category == "other", AdminPurchase.entry_date >= first, AdminPurchase.entry_date <= last).all())
    cash_rows = [] if buyer == "admin" else (
        CashPurchase.query.join(CashAccount).filter(CashPurchase.status == "approved", CashPurchase.category == "other", CashPurchase.project_id.is_(None),
                                                    CashPurchase.entry_date >= first, CashPurchase.entry_date <= last).all())
    if buyer.startswith("worker-"):
        cash_rows = [c for c in cash_rows if f"worker-{c.account.worker_id}" == buyer]
    # One list for both: (the row, its type, who bought it, what it was paid from) - the admin's from an account, an employee's from their cash.
    rows = [(p, p.expense_head, ADMIN, p.payment_account) for p in admin_rows] + [
        (c, "", c.account.worker.name, f"Cash given to {c.account.worker.name}") for c in cash_rows]
    if head != "all":
        rows = [r for r in rows if r[1] == head]
    order = {h: i for i, h in enumerate(EXPENSE_HEADS)}
    rows.sort(key=lambda r: (order.get(r[1], len(order)), r[0].entry_date, isinstance(r[0], CashPurchase), r[0].id))      # each type's rows sit together

    by_head, count_head, by_account, by_buyer, count_buyer = Counter(), Counter(), Counter(), Counter(), Counter()
    for p, p_head, who, paid_from in rows:
        key = p_head or NO_TYPE
        by_head[key] += float(p.amount)
        count_head[key] += 1
        by_account[paid_from or "(not set)"] += float(p.amount)
        by_buyer[who] += float(p.amount)
        count_buyer[who] += 1
    shown = [h for h in EXPENSE_HEADS if head in ("all", h)] + ([NO_TYPE] if by_head.get(NO_TYPE) else [])
    total = round(sum(by_head.values()), 2)

    buyer_label = next((o["label"] for o in buyer_options() if o["value"] == buyer), "Everyone")
    summary = [["Expenses report", None], ["Month", label], ["Type", "All types" if head == "all" else head], ["Purchased by", buyer_label],
               ["Generated", today_local()], [None, None],
               ["Entries", len(rows)], [f"Total spent ({cur})", total], [f"GST included ({cur})", round(sum(float(r[0].gst_amount) for r in rows), 2)],
               [None, None], [f"Spent in {label}, by type", None], ["Type", "Entries", cur]]
    summary += [[h, count_head[h], round(by_head[h], 2)] for h in shown]
    summary += [["Total", len(rows), total], [None, None], [f"Spent in {label}, by account", None], ["Account", cur]]
    summary += [[k, round(v, 2)] for k, v in sorted(by_account.items())] or [["(nothing spent)", 0]]
    summary += [[None, None], [f"Spent in {label}, by person", None], ["Person", "Entries", cur]]
    summary += [[k, count_buyer[k], round(v, 2)] for k, v in sorted(by_buyer.items())] or [["(nothing spent)", 0, 0]]
    titles = {"Expenses report", f"Spent in {label}, by type", f"Spent in {label}, by account", f"Spent in {label}, by person", "Type", "Account", "Person", "Total"}
    bold = {i for i, r in enumerate(summary) if r[0] in titles}

    detail = [[p.entry_date, p_head or NO_TYPE, p.material_name, p.supplier, float(p.amount), float(p.gst_amount), paid_from, who, p.note,
               p.created_by.name if p.created_by else "", to_local(p.created_at)] for p, p_head, who, paid_from in rows]
    return [
        {"name": "Summary", "rows": summary, "bold_rows": bold},
        {"name": "Expenses", "freeze": 1, "bold_rows": {0}, "filter": True, "rows": [
            ["Date", "Type", "What it was for", "Supplier", f"Amount ({cur})", f"GST included ({cur})", "Paid from", "Purchased by", "Note", "Entered by", "Entered on"]] + detail},
    ]
