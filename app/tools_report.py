"""The Tools & equipment monthly report (kohal, 2026-12-22: "i need tools and equipment report subtab in report section"). Same template as the other
monthly reports (app/reports.py registers it): pick a month, get one Excel file rebuilt from the live records, also shown on screen.

Where every tool stood is "as at the end of the month picked", worked out from the approved entries up to then (app/tools.py tally), so an old month
shows how things were then. What happened in the month itself is listed by kind:
  Summary         - every tool: in the store, with mistris, under repair and the total at the month end, and what was bought and added in the month.
  Purchases       - tools bought in the month: quantity, rate, amount, who from, and what it was paid from.
  Stock additions - tools added to the store with no money involved.
  Movements       - given to a mistri, taken back (damaged or for repair) and passed between mistris.
  With mistris    - who had what at the month end, and since when.
Only entries the admin has approved count; one still waiting is not here (it changes no count either)."""

import calendar
from collections import Counter
from datetime import date

from .models import Tool, ToolEntry, User, Worker, settings_for_client
from .timeutil import today_local
from .tools import tally

ACTIONS = {"assign": "Given to a mistri", "remove": "Taken back (damaged / for repair)", "move": "Moved between mistris"}


def tools_report(year, month):
    cur = settings_for_client()["currency"]
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    label = first.strftime("%B %Y")
    standing = tally(until=last)
    tools = {t.id: t for t in Tool.query.order_by(Tool.name).all()}
    entries = (ToolEntry.query.filter(ToolEntry.status == "approved", ToolEntry.entry_date >= first, ToolEntry.entry_date <= last)
               .order_by(ToolEntry.entry_date, ToolEntry.id).all())
    people = {u.code: u.name for u in User.query.filter(User.code.in_({c for e in entries for c in (e.created_by_code, e.approved_by_code) if c})).all()}
    by = lambda code: people.get(code, "")

    bought, bought_amount, added = Counter(), Counter(), Counter()
    purchases, additions, movements = [], [], []
    for e in entries:
        name = tools[e.tool_id].name
        if e.kind == "purchase":
            bought[e.tool_id] += e.qty
            bought_amount[e.tool_id] += float(e.amount or 0)
            purchases.append([e.entry_date, name, e.qty, float(e.rate) if e.rate is not None else None, float(e.amount) if e.amount is not None else None,
                              e.supplier, e.payment_account or (f"Cash given to {by(e.created_by_code)}" if e.created_by_code else ""), e.remark,
                              by(e.created_by_code), by(e.approved_by_code)])
        elif e.kind == "stock":
            added[e.tool_id] += e.qty
            additions.append([e.entry_date, name, e.qty, float(e.rate) if e.rate is not None else None, e.remark, by(e.created_by_code)])
        else:
            movements.append([e.entry_date, name, ACTIONS.get(e.kind, e.kind), e.qty, e.from_name, e.to_name, e.purpose, e.remark,
                              by(e.created_by_code), by(e.approved_by_code)])

    summary_rows = []
    for tid, t in tools.items():
        c = standing.get(tid, {"store": 0, "repair": 0, "held": {}})
        out = sum(n for n in c["held"].values() if n > 0)
        total = c["store"] + out + c["repair"]
        if not total and not bought[tid] and not added[tid]:
            continue                                      # a tool that has not existed yet at the month end (or has gone to nothing) and did nothing
        summary_rows.append([t.name, t.description, c["store"], out, c["repair"], total, bought[tid], added[tid], round(bought_amount[tid], 2)])
    totals = ["Total", None] + [round(sum(r[i] for r in summary_rows), 2) if i == 8 else sum(r[i] for r in summary_rows) for i in range(2, 9)]
    head = [["Tools & equipment report", None], ["Month", label], ["Standing as at", last if last < today_local() else today_local()],
            ["Kinds of tool", len(summary_rows)], ["Pieces owned", totals[5]], [f"Spent on purchases in {label} ({cur})", totals[8]],
            ["Generated", today_local()], [None, None]]
    table_header = ["Tool", "Description", "In store", "With mistris", "Under repair", "Total", f"Bought in {label}", f"Added to stock in {label}",
                    f"Spent in {label} ({cur})"]
    rows = head + [table_header] + summary_rows + [totals]

    # Who had what at the month end: the net of every hand-over, and the day of the latest hand-over to them.
    names = {w.id: w.name for w in Worker.query.filter_by(employment_type="daily_wages")}
    latest = {}
    for e in ToolEntry.query.filter(ToolEntry.status == "approved", ToolEntry.entry_date <= last, ToolEntry.kind.in_(("assign", "move"))):
        key = (e.tool_id, e.to_worker_id)
        latest[key] = max(latest.get(key, e.entry_date), e.entry_date)
    holding = []
    for tid, c in standing.items():
        for wid, n in c["held"].items():
            if n > 0:
                holding.append([names.get(wid, "Former mistri"), tools[tid].name, n, latest.get((tid, wid))])
    holding.sort(key=lambda r: (r[0].lower(), r[1].lower()))

    def sheet(name, header, body):
        return {"name": name, "freeze": 1, "bold_rows": {0}, "filter": True, "rows": [header] + body}

    return [
        {"name": "Summary", "rows": rows, "bold_rows": {0, len(head), len(rows) - 1}},
        sheet("Purchases", ["Date", "Tool", "Qty", f"Rate ({cur})", f"Amount ({cur})", "Bought from", "Paid from", "Remark", "Entered by", "Approved by"], purchases),
        sheet("Stock additions", ["Date", "Tool", "Qty", f"Rate ({cur})", "Remark", "Entered by"], additions),
        sheet("Movements", ["Date", "Tool", "What happened", "Qty", "From", "To", "Purpose / reason", "Remark", "Entered by", "Approved by"], movements),
        sheet("With mistris", ["Mistri", "Tool", "Qty", "Given on"], holding),
    ]
