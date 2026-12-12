"""The Expenses monthly report, by expense type (kohal, 2026-12-12: "i need report of these heads as well" - the types an admin purchase is
filed under: Office expenses, Travelling expenses, Bank EMI and so on, constants.EXPENSE_HEADS). Same template as the other monthly reports
(app/reports.py registers it): pick a month, and optionally one type, and download one Excel file rebuilt from the live records.

Only what the admin paid out of an account as an "other expense" is here; a material purchase is stock, and has its own Inventory report."""

import calendar
from collections import Counter
from datetime import date
from decimal import Decimal

from .constants import EXPENSE_HEADS
from .models import AdminPurchase, settings_for_client
from .timeutil import to_local, today_local

NO_TYPE = "(no type)"                  # an older expense filed before the type was asked for
HEAD_OPTIONS = [{"value": "all", "label": "All types"}] + [{"value": h, "label": h} for h in EXPENSE_HEADS]


def expenses_report(year, month, head="all"):
    cur = settings_for_client()["currency"]
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    label = first.strftime("%B %Y")
    rows = (AdminPurchase.query.filter(AdminPurchase.category == "other", AdminPurchase.entry_date >= first, AdminPurchase.entry_date <= last)
            .order_by(AdminPurchase.entry_date, AdminPurchase.id).all())
    if head != "all":
        rows = [p for p in rows if p.expense_head == head]
    order = {h: i for i, h in enumerate(EXPENSE_HEADS)}
    rows.sort(key=lambda p: (order.get(p.expense_head, len(order)), p.entry_date, p.id))      # each type's rows sit together

    by_head, count_head, by_account = Counter(), Counter(), Counter()
    for p in rows:
        key = p.expense_head or NO_TYPE
        by_head[key] += float(p.amount)
        count_head[key] += 1
        by_account[p.payment_account or "(not set)"] += float(p.amount)
    shown = [h for h in EXPENSE_HEADS if head in ("all", h)] + ([NO_TYPE] if by_head.get(NO_TYPE) else [])
    total = round(sum(by_head.values()), 2)

    summary = [["Expenses report", None], ["Month", label], ["Type", "All types" if head == "all" else head], ["Generated", today_local()], [None, None],
               ["Entries", len(rows)], [f"Total spent ({cur})", total], [f"GST included ({cur})", round(sum(float(p.gst_amount) for p in rows), 2)],
               [None, None], [f"Spent in {label}, by type", None], ["Type", "Entries", cur]]
    summary += [[h, count_head[h], round(by_head[h], 2)] for h in shown]
    summary += [["Total", len(rows), total], [None, None], [f"Spent in {label}, by account", None], ["Account", cur]]
    summary += [[k, round(v, 2)] for k, v in sorted(by_account.items())] or [["(nothing spent)", 0]]
    titles = {"Expenses report", f"Spent in {label}, by type", f"Spent in {label}, by account", "Type", "Account", "Total"}
    bold = {i for i, r in enumerate(summary) if r[0] in titles}

    detail = [[p.entry_date, p.expense_head or NO_TYPE, p.material_name, p.supplier, float(p.amount), float(p.gst_amount), p.payment_account, p.note,
               p.created_by.name if p.created_by else "", to_local(p.created_at)] for p in rows]
    return [
        {"name": "Summary", "rows": summary, "bold_rows": bold},
        {"name": "Expenses", "freeze": 1, "bold_rows": {0}, "filter": True, "rows": [
            ["Date", "Type", "What it was for", "Supplier", f"Amount ({cur})", f"GST included ({cur})", "Paid from", "Note", "Entered by", "Entered on"]] + detail},
    ]
