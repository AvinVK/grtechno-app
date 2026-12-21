"""Tools and equipment (kohal, 2026-12-17: "a new module: tools and equipment management ... accessed by project manager and approved by
admin"): what the company owns, and who has it. Everything is counted by quantity, and only from entries the admin has approved -

  - purchase: bought into the store (name, description, qty, rate, bought from, how it was paid, date, remark).
  - stock:    added to the store with no money involved (name, description, qty, and a rate if known) - tools already owned, or given.
  - assign:   a tool from the store given to a mistri.
  - remove:   taken back from a mistri because it is damaged or went for repair (purpose, remark) - it is then "under repair".
  - move:     passed from one mistri to another (reason, remark).

A mistri is a daily-wage employee (kohal: "daily wages guys are considered mistri"). Entries by anyone but the admin wait for the admin and change
no count until approved; the admin's own are approved at once. A purchase by a project manager is paid from their own allocated cash once approved
(they never see a bank account - same rule as project expenses, app/project_cash.py); the admin's names the bank account, and the Accounts page
shows the debit (app/accounts.py)."""

from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, g, jsonify, render_template, request

from . import project_cash
from .accounts import spend_error
from .constants import PAYMENT_ACCOUNTS
from .extensions import db
from .material_match import MIN_LENGTH, THRESHOLD, similarity
from .models import CashPurchase, Supplier, Tool, ToolEntry, Worker, settings_for_client, utcnow
from .modules import can_write, check_module
from .timeutil import today_local
from .validation import api_errors

bp = Blueprint("tools", __name__)
api_errors(bp)

KINDS = ("purchase", "stock", "assign", "remove", "move")
URL_KINDS = {"purchases": "purchase", "stock": "stock", "assignments": "assign", "removals": "remove", "movements": "move"}
MAX_QTY = 100000


@bp.before_request
def _tools_module():
    check_module("tools", write=request.method not in ("GET", "HEAD"))


@bp.get("/tools")
def page():
    return render_template("tools.html")


def mistris():
    """Who a tool can be given to: the daily-wage employees."""
    return Worker.query.filter_by(employment_type="daily_wages").order_by(Worker.name).all()


def tally(extra=None, until=None):
    """Where every tool is, from the approved entries: {tool_id: {"store": n, "repair": n, "held": {worker_id: n}}}. `extra` is one more entry to count as if
    it were approved, for asking whether approving it would work. `until` counts only what happened on or before that day (the Tools report, as at a month end)."""
    counts = {}
    query = ToolEntry.query.filter_by(status="approved")
    if until is not None:
        query = query.filter(ToolEntry.entry_date <= until)
    rows = query.all()
    if extra is not None:
        rows.append(extra)
    for e in rows:
        c = counts.setdefault(e.tool_id, {"store": 0, "repair": 0, "held": {}})
        held = c["held"]
        if e.kind in ("purchase", "stock"):
            c["store"] += e.qty
        elif e.kind == "assign":
            c["store"] -= e.qty
            held[e.to_worker_id] = held.get(e.to_worker_id, 0) + e.qty
        elif e.kind == "remove":
            held[e.from_worker_id] = held.get(e.from_worker_id, 0) - e.qty
            c["repair"] += e.qty
        elif e.kind == "move":
            held[e.from_worker_id] = held.get(e.from_worker_id, 0) - e.qty
            held[e.to_worker_id] = held.get(e.to_worker_id, 0) + e.qty
    return counts


def _empty():
    return {"store": 0, "repair": 0, "held": {}}


def shortfall(entry):
    """Why this entry can't happen with what is approved right now, or None. A tool has to be in the store to be given out, and with the mistri to
    be taken back or passed on."""
    c = tally().get(entry.tool_id, _empty())
    name = entry.tool.name
    if entry.kind == "assign" and entry.qty > c["store"]:
        return f"Only {c['store']} {name} in the store" if c["store"] > 0 else f"There is no {name} in the store"
    if entry.kind in ("remove", "move"):
        have = c["held"].get(entry.from_worker_id, 0)
        if entry.qty > have:
            return f"{entry.from_name} has only {have} {name}" if have > 0 else f"{entry.from_name} has no {name}"
    return None


def _payload():
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    return payload


def _text(payload, name, limit, errors, required=False, label=None):
    value = payload.get(name)
    value = "" if value is None else str(value).strip()
    if required and not value:
        errors[name] = f"Enter {label or name}"
    elif len(value) > limit:
        errors[name] = f"Keep it under {limit} characters"
    return value


def _number(payload, name, errors, label, whole=False):
    raw = payload.get(name)
    try:
        value = Decimal(str(raw).strip())
        if not value.is_finite() or (whole and value != value.to_integral_value()):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        errors[name] = f"Enter {label}" + (" as a whole number" if whole else "")
        return None
    if value <= 0 or (whole and value > MAX_QTY) or value > Decimal("99999999"):
        errors[name] = f"{label[0].upper()}{label[1:]} must be more than zero" if value <= 0 else "That is too large"
        return None
    return int(value) if whole else value


def _date(payload, errors):
    from datetime import date
    try:
        when = date.fromisoformat(str(payload.get("entry_date")))
    except ValueError:
        errors["entry_date"] = "Pick the date"
        return None
    if when > today_local():
        errors["entry_date"] = "That day hasn't happened yet"
        return None
    return when


def _mistri(payload, key, errors, label):
    worker = None
    try:
        worker = db.session.get(Worker, int(payload.get(key)))
    except (TypeError, ValueError):
        pass
    if worker is None or worker.employment_type != "daily_wages":
        errors[key] = f"Pick {label}"
        return None
    return worker


def _own_cash(payload, errors):
    """For anyone but the admin: the cash this purchase will come out of (None, with why in `errors`, when there isn't any)."""
    if payload.get("payment_account") not in (None, ""):
        errors["payment_account"] = "Only the admin can choose a bank account"
    own = project_cash.cash_account_of(g.user)
    if own is None:
        errors.setdefault("rate", project_cash.NO_CASH)
    return own


def _tool_for_purchase(payload, errors):
    """The tool being bought: one already on the list (matched on its name, ignoring capitals) or a new one - made when the purchase is saved."""
    name = _text(payload, "name", 120, errors, required=True, label="the tool or equipment name")
    description = _text(payload, "description", 300, errors)
    if not name or errors.get("name"):
        return None, description
    tool = Tool.query.filter(db.func.lower(Tool.name) == name.lower()).first()
    if tool is None:
        tool = Tool(name=name, description=description)
        db.session.add(tool)
        db.session.flush()
    elif description and not tool.description:
        tool.description = description
    return tool, description


def _tool_picked(payload, errors):
    tool = None
    try:
        tool = db.session.get(Tool, int(payload.get("tool_id")))
    except (TypeError, ValueError):
        pass
    if tool is None:
        errors["tool_id"] = "Pick the tool or equipment"
    return tool


@bp.get("/api/tools")
def overview():
    counts = tally()
    names = {w.id: w.name for w in Worker.query.filter_by(employment_type="daily_wages")}
    # When each mistri was handed each tool (kohal, 2026-12-21: "not clear when and to whom its assigned"): the latest approved hand-over to them -
    # given from the store or moved over from another mistri - and how many hand-overs there were, so the page can say "last given" when it isn't just one.
    given = {}
    for e in ToolEntry.query.filter(ToolEntry.status == "approved", ToolEntry.kind.in_(("assign", "move"))):
        when, n = given.get((e.tool_id, e.to_worker_id), (None, 0))
        given[(e.tool_id, e.to_worker_id)] = (e.entry_date if when is None or e.entry_date > when else when, n + 1)
    tools = []
    for t in Tool.query.order_by(Tool.name).all():
        c = counts.get(t.id, _empty())
        holders = [{"worker_id": wid, "name": names.get(wid, "Former mistri"), "qty": n,
                    "since": given[(t.id, wid)][0].isoformat() if (t.id, wid) in given else None,
                    "hand_overs": given[(t.id, wid)][1] if (t.id, wid) in given else 0}
                   for wid, n in c["held"].items() if n > 0]
        holders.sort(key=lambda r: r["name"].lower())
        out = sum(r["qty"] for r in holders)
        tools.append({"id": t.id, "name": t.name, "description": t.description, "in_store": c["store"], "with_mistris": out, "under_repair": c["repair"],
                      "total": c["store"] + out + c["repair"], "holders": holders})
    own = None if g.user.is_admin else project_cash.cash_account_of(g.user)
    return jsonify(
        tools=tools, mistris=[{"id": w.id, "name": w.name} for w in mistris()],
        suppliers=[s.name for s in Supplier.query.order_by(Supplier.name)],
        payment_accounts=list(PAYMENT_ACCOUNTS) if g.user.is_admin else [], is_admin=g.user.is_admin, can_write=can_write(g.user, "tools"),
        my_cash=float(own.remaining) if own is not None else None, currency=settings_for_client()["currency"],
        waiting=ToolEntry.query.filter_by(status="pending").count() if g.user.is_admin else 0)


@bp.get("/api/tools/similar")
def similar():
    """The tools already on the list whose names look like a typed one (kohal, 2026-12-21: the same duplicate warning materials have - "Angel grinder"
    against "Angle grinder", "grinder angle", spacing and a letter or two out; see app/material_match.py for how names are compared). Most alike first."""
    name = request.args.get("name", "")[:120].strip()
    if len(name) < MIN_LENGTH:
        return jsonify(matches=[])
    counts = tally()
    found = sorted(((similarity(name, t.name), t) for t in Tool.query.all()), key=lambda x: (-x[0], x[1].name.lower()))
    return jsonify(matches=[{"id": t.id, "code": "", "name": t.name, "unit": "", "stock_qty": (lambda c: c["store"] + sum(c["held"].values()) + c["repair"])(counts.get(t.id, _empty())),
                             "score": round(score, 2)} for score, t in found[:3] if score >= THRESHOLD])


@bp.patch("/api/tools/<int:tool_id>")
def edit_tool(tool_id):
    """Fix a tool's name or description (kohal, 2026-12-18: an Edit on the tools in stock - the admin and project managers). Only the words change, never a
    count, so there is nothing to approve; every entry follows the new name because it points at the tool, not at its name."""
    tool = db.session.get(Tool, tool_id)
    if tool is None:
        abort(404, "That tool no longer exists")
    payload = _payload()
    errors = {}
    name = _text(payload, "name", 120, errors, required=True, label="the tool or equipment name")
    description = _text(payload, "description", 300, errors)
    if name and not errors.get("name"):
        clash = Tool.query.filter(db.func.lower(Tool.name) == name.lower(), Tool.id != tool.id).first()
        if clash is not None:
            errors["name"] = "There is already a tool with that name"
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    tool.name, tool.description = name, description
    db.session.commit()
    return jsonify(tool={"id": tool.id, "name": tool.name, "description": tool.description})


@bp.get("/api/tools/entries")
def entries():
    rows = ToolEntry.query.order_by(ToolEntry.entry_date.desc(), ToolEntry.id.desc()).limit(500).all()
    return jsonify(entries=[e.to_dict() for e in rows])


@bp.get("/api/tools/by-mistri")
def by_mistri():
    """Option 5: for each mistri, the tools they have now."""
    names = {w.id: w.name for w in mistris()}
    tool_names = {t.id: t.name for t in Tool.query}
    people = {}
    for tool_id, c in tally().items():
        for wid, n in c["held"].items():
            if n > 0 and wid in names:
                people.setdefault(wid, []).append({"tool_id": tool_id, "tool_name": tool_names[tool_id], "qty": n})
    out = [{"id": wid, "name": names[wid], "items": sorted(items, key=lambda i: i["tool_name"].lower()), "total": sum(i["qty"] for i in items)}
           for wid, items in people.items()]
    out.sort(key=lambda r: r["name"].lower())
    return jsonify(mistris=out)


@bp.post("/api/tools/<url_kind>")
def add_entry(url_kind):
    kind = URL_KINDS.get(url_kind)
    if kind is None:
        abort(404)
    payload = _payload()
    errors = {}
    entry = ToolEntry(kind=kind, created_by_code=g.user.code, status="pending")
    own = None
    if kind == "stock":
        tool, _ = _tool_for_purchase(payload, errors)
        entry.qty = _number(payload, "qty", errors, "how many", whole=True) or 1
        if payload.get("rate") not in (None, ""):          # what each cost, if known - nothing is paid or deducted here
            entry.rate = _number(payload, "rate", errors, "the rate")
    elif kind == "purchase":
        tool, _ = _tool_for_purchase(payload, errors)
        qty = _number(payload, "qty", errors, "how many", whole=True)
        rate = _number(payload, "rate", errors, "the rate")
        entry.supplier = _text(payload, "supplier", 120, errors)
        account = payload.get("payment_account")
        if g.user.is_admin:
            if account not in PAYMENT_ACCOUNTS:
                errors["payment_account"] = "Choose the account it was paid from"
            entry.payment_account = account if account in PAYMENT_ACCOUNTS else ""
        else:
            own = _own_cash(payload, errors)
        entry.qty, entry.rate = qty or 1, rate
        entry.amount = (rate * qty).quantize(Decimal("0.01")) if rate is not None and qty else None
    else:
        tool = _tool_picked(payload, errors)
        entry.qty = _number(payload, "qty", errors, "how many", whole=True) or 1
        if kind == "assign":
            worker = _mistri(payload, "to_worker_id", errors, "the mistri it is given to")
            entry.to_worker_id, entry.to_name = (worker.id, worker.name) if worker else (None, "")
        else:
            worker = _mistri(payload, "from_worker_id", errors, "the mistri it is taken from")
            entry.from_worker_id, entry.from_name = (worker.id, worker.name) if worker else (None, "")
            if kind == "move":
                to = _mistri(payload, "to_worker_id", errors, "the mistri it is given to")
                entry.to_worker_id, entry.to_name = (to.id, to.name) if to else (None, "")
                if worker and to and worker.id == to.id:
                    errors["to_worker_id"] = "Pick a different mistri"
            entry.purpose = _text(payload, "purpose", 200, errors, required=True, label="the purpose" if kind == "remove" else "the reason")
    entry.entry_date = today_local() if kind == "stock" else _date(payload, errors)
    entry.remark = _text(payload, "remark", 500, errors)
    if tool is not None:
        entry.tool, entry.tool_id = tool, tool.id
    if not errors and kind != "purchase" and (problem := shortfall(entry)):
        errors["qty"] = problem
    if not errors and kind == "purchase":
        if own is not None and entry.amount > own.remaining:
            errors["rate"] = f"You have only {own.remaining:,.0f} of cash left"
        elif own is None and (short := spend_error(entry.payment_account, entry.amount, entry.entry_date)):
            errors["payment_account"] = short
    if errors:
        db.session.rollback()
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    db.session.add(entry)
    if g.user.is_admin:
        entry.status, entry.approved_by_code, entry.approved_at = "approved", g.user.code, utcnow()
        _settle_purchase(entry, None)
    db.session.commit()
    return jsonify(entry=entry.to_dict()), 201


def _settle_purchase(entry, account):
    """Who is paying for an approved purchase. A bank account was named (the admin's own): nothing more to do, Accounts reads it from the entry.
    Otherwise it comes out of the buyer's cash now, and shows in their cash history. A new supplier is added to the list."""
    if entry.kind != "purchase":
        return
    if entry.supplier and not Supplier.query.filter(db.func.lower(Supplier.name) == entry.supplier.lower()).first():
        db.session.add(Supplier(name=entry.supplier[:160]))
    if entry.payment_account:
        return
    account.spent_total += entry.amount
    row = CashPurchase(account=account, entry_date=entry.entry_date, material_name=f"Tool · {entry.tool.name}"[:120], quantity=entry.qty, amount=entry.amount,
                       supplier=entry.supplier, note=entry.remark[:500], category="other", status="approved", created_by_code=entry.created_by_code,
                       approved_by_code=g.user.code, approved_at=utcnow())
    db.session.add(row)
    db.session.flush()
    entry.cash_purchase_id = row.id


def _pending_or_404(entry_id):
    entry = db.session.get(ToolEntry, entry_id)
    if entry is None:
        abort(404, "That entry no longer exists")
    if entry.status != "pending":
        abort(409, f"That entry is already {entry.status}")
    return entry


def _admin_only():
    if not g.user.is_admin:
        abort(403, "Only the admin can approve this.")


@bp.post("/api/tools/entries/<int:entry_id>/approve")
def approve(entry_id):
    _admin_only()
    entry = _pending_or_404(entry_id)
    account = None
    if entry.kind == "purchase":
        from .models import User
        buyer = db.session.get(User, entry.created_by_code)
        account = project_cash.cash_account_of(buyer) if buyer else None
        if account is None:
            return jsonify(error="That person has no cash account to pay this from - reject this entry."), 409
        if entry.amount > account.remaining:
            return jsonify(error=f"{entry.created_by.name if entry.created_by else 'They'} has only {account.remaining:,.0f} of cash left - reject this entry."), 409
    elif problem := shortfall(entry):
        return jsonify(error=f"{problem} - reject this entry."), 409
    entry.status, entry.approved_by_code, entry.approved_at = "approved", g.user.code, utcnow()
    _settle_purchase(entry, account)
    db.session.commit()
    return jsonify(entry=entry.to_dict())


@bp.post("/api/tools/entries/<int:entry_id>/reject")
def reject(entry_id):
    _admin_only()
    entry = _pending_or_404(entry_id)
    entry.status, entry.approved_by_code, entry.approved_at = "rejected", g.user.code, utcnow()
    db.session.commit()
    return jsonify(entry=entry.to_dict())
