"""The Bills monthly report (kohal, 2026-12-21: "add bill report subtab in reports. have the billed, received and remaining for each project along
with other details in excel"). Same template as the other monthly reports (app/reports.py registers it): pick a month, get one Excel file rebuilt
from the live records.

Everything is "as at the end of the month picked", so an old month shows how things stood then:
  Summary   - one line per project that had been billed by then: what was billed, what reached the account (after TDS), the TDS held back, and what is
              still left to receive; plus what was billed and received in that month alone.
  Bills     - every bill raised up to the end of the month, with all its details, what it had received and what was left, and whether it was open.
  Receipts  - every payment received in the month itself.
The figures are worked out the way a bill's own card works them out (app/billing.py): left = the bill's total less the base amount and GST of what was
received, and nothing is left once the whole base amount has been received."""

import calendar
from collections import Counter
from datetime import date
from decimal import Decimal

from .billing import TYPE_LABELS
from .models import Project, ProjectBill, settings_for_client
from .timeutil import today_local

ZERO = Decimal(0)


def _standing(bill, last):
    """How a bill stood at the end of the month: (received after TDS, TDS held, left to receive, status, date of the last receipt, or None)."""
    paid = [p for p in bill.payments if p.paid_date <= last]
    received = sum((p.amount_received for p in paid), ZERO)
    tds = sum((p.tds_amount for p in paid), ZERO)
    base_left = bill.amount - sum((p.base_amount for p in paid), ZERO)
    if base_left <= 0:
        return received, tds, ZERO, "Paid", max((p.paid_date for p in paid), default=None)
    left = max(bill.total_amount - sum((p.base_amount + p.gst_amount for p in paid), ZERO), ZERO)
    return received, tds, left, "Part paid" if paid else "Open", max((p.paid_date for p in paid), default=None)


def bills_report(year, month):
    cur = settings_for_client()["currency"]
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    label = first.strftime("%B %Y")
    bills = (ProjectBill.query.join(Project).filter(ProjectBill.bill_date <= last).order_by(ProjectBill.project_id, ProjectBill.bill_date, ProjectBill.id).all())

    bill_rows, per_project = [], {}
    for b in bills:
        received, tds, left, status, last_paid = _standing(b, last)
        bill_rows.append([b.project.code, b.project.title, b.bill_no, TYPE_LABELS.get(b.bill_type, "Bill"), b.bill_date, b.po_no, b.po_date, b.party_name,
                          b.gst_no, b.address, b.particulars, b.uom, float(b.qty), float(b.amount), float(b.gst_percent), float(b.gst_amount),
                          float(b.total_amount), float(received), float(tds), float(left), status, last_paid, "Yes" if b.bill_filename else "No",
                          b.created_by.name if b.created_by else ""])
        t = per_project.setdefault(b.project_id, {"project": b.project, "count": 0, "billed": ZERO, "received": ZERO, "tds": ZERO, "left": ZERO,
                                                  "billed_month": ZERO})
        t["count"] += 1
        t["billed"] += b.total_amount
        t["received"] += received
        t["tds"] += tds
        t["left"] += left
        if b.bill_date >= first:
            t["billed_month"] += b.total_amount

    receipts, received_month = [], Counter()
    for b in bills:
        for p in b.payments:
            if first <= p.paid_date <= last:
                receipts.append([b.project.code, b.project.title, b.bill_no, p.paid_date, float(p.base_percent), float(p.base_amount), float(p.gst_amount),
                                 float(p.tds_percent), float(p.tds_amount), float(p.amount_received), p.payment_account, p.mode,
                                 p.created_by.name if p.created_by else ""])
                received_month[b.project_id] += p.amount_received
    receipts.sort(key=lambda r: (r[0], r[3]))

    summary_rows = [[t["project"].code, t["project"].title, t["project"].client.name if t["project"].client else "", t["count"], float(t["billed"]),
                     float(t["received"]), float(t["tds"]), float(t["left"]), float(t["billed_month"]), float(received_month[pid])]
                    for pid, t in per_project.items()]
    total = ["Total", None, None] + [round(sum(r[i] for r in summary_rows), 2) for i in range(3, 10)]
    head = [["Bills report", None], ["Month", label], ["Standing as at", last if last < today_local() else today_local()],
            ["Projects billed", len(summary_rows)], ["Bills raised", len(bill_rows)], ["Generated", today_local()], [None, None]]
    table_header = ["Project", "Title", "Client", "Bills raised to date", f"Billed to date ({cur})", f"Received to date ({cur})", f"TDS held to date ({cur})",
                    f"Left to receive ({cur})", f"Billed in {label} ({cur})", f"Received in {label} ({cur})"]
    rows = head + [table_header] + summary_rows + [total]

    def sheet(name, header, body):
        return {"name": name, "freeze": 1, "bold_rows": {0}, "filter": True, "rows": [header] + body}

    return [
        {"name": "Summary", "rows": rows, "bold_rows": {0, len(head), len(rows) - 1}},
        sheet("Bills", ["Project", "Title", "Bill no.", "Bill type", "Bill date", "PO no.", "PO date", "Party", "GST no.", "Address", "Particulars", "UOM", "Qty",
                        f"Amount ({cur})", "GST %", f"GST amt ({cur})", f"Total ({cur})", f"Received ({cur})", f"TDS held ({cur})", f"Left to receive ({cur})",
                        "Status", "Last received on", "Bill file attached", "Raised by"], bill_rows),
        sheet("Receipts", ["Project", "Title", "Bill no.", "Date", "Base amt %", f"Base amt ({cur})", f"GST amt ({cur})", "TDS %", f"TDS amt ({cur})",
                           f"Received ({cur})", "Bank account", "Mode", "Recorded by"], receipts),
    ]
