"""Accounts (kohal, 2026-10-31: "for admin, i want Accounts block in me tab. it should have all the bank accounts,
and when clicking on one, it should show the debits and credits and who requested it, when it happened and what
was the reason (fooding, petrol, salary, wages etc)").

Admin only. There is no ledger table of its own: every place that records money already says which account it went
through (constants.PAYMENT_ACCOUNTS), so this page reads them all and lines them up -

  Credits (money in):  project payments received, bill payments received (after TDS), lead advances, self transfers in.
  Debits (money out):  salary and wages paid, salary advances given, commission paid (each part), fooding allotted, cash handed to an employee for purchases, petrol
                       paid out, inventory bought for cash, what the admin bought directly (admin purchases), payments made to
                       suppliers, self transfers out.

An account can have an opening balance and date (AccountOpening): entries dated before that day are left out, and the balance is
the opening amount plus what came in, less what went out, from that day on (the day itself counts).

Left out on purpose, because the money already left through one of the above: an employee's own fooding expense
and what they buy with the cash they were handed. Entries made before the account list existed carry an older
mode ("Cash", "UPI"...) and belong to no account, so they are not here.

Every entry also carries the time it was entered, hh:mm:ss in local time (kohal, 2026-12-11: "i want timestamps like hh:mm:ss for every account
transaction ... just like how bank statements have"), and a day's entries are in that order. The date stays the day the money moved; an entry typed
in on a later day also says which day that was ("entered"). Most records always kept when they were made. Project payments, salary / wages and lead
advances did not, until 2026-12-11; for those from before, the time is worked out from what was kept (see _advance_times), never written back."""

from datetime import datetime
from decimal import Decimal

from flask import Blueprint, abort, current_app, g, jsonify, render_template, request
from sqlalchemy import true

from .constants import BILL_TYPES, ON_CREDIT, PAYMENT_ACCOUNTS
from .extensions import db
from .models import (
    AccountOpening, AccountTransfer, Activity, AdminPurchase, CashPurchase, CommissionPayment, CashTopup, PetrolPayout, SalaryAdvance, SupplierPayment, ToolEntry, FoodingEntry, Lead, MaterialMovement, PetrolEntry, Project, ProjectBillCreditNote, ProjectBillPayment, ProjectPayment, User, WorkerPayment, settings_for_client,
)
from .timeutil import to_local, today_local
from .validation import Fields, api_errors, parse_money

bp = Blueprint("accounts", __name__)
api_errors(bp)


@bp.before_request
def _admin_only():
    if not g.user.is_admin:
        abort(403, "Only the admin can see the accounts.")


def _day(value):
    if value is None:
        return None
    return (to_local(value).date() if isinstance(value, datetime) else value).isoformat()


def _name(code):
    user = User.query.get(code) if code else None
    return user.name if user else None


def _row(kind, when, amount, reason, party, detail="", requested_by=None, approved_by=None, transfer_id=None, account="", at=None):
    """One ledger line. `at` is when it was entered (naive UTC, or None when that was never kept): "time" is its local hh:mm:ss, and "entered" the
    local day it was entered when that is not the entry's own date (typed in later, or ahead)."""
    day = _day(when)
    local = to_local(at) if at is not None else None
    entered = local.date().isoformat() if local is not None else None
    return {"kind": kind, "date": day, "amount": float(amount), "reason": reason, "party": party,
            "detail": detail, "requested_by": requested_by, "approved_by": approved_by, "transfer_id": transfer_id, "account": account or "",
            "time": local.strftime("%H:%M:%S") if local is not None else None, "entered": entered if entered != day else None,
            "at": local.strftime("%Y-%m-%dT%H:%M:%S") if local is not None else None}


def _advance_times():
    """{lead id: when its advance was entered} for leads from before that was kept (Lead.advance_recorded_at): the moment its work order and
    advance were filled in moved it to "Work order & advance" (the lead's history logs that), or else - entered at the same time as it was won -
    when it was won. Read only; nothing is written back."""
    times = {}
    for a in Activity.query.filter(Activity.kind == "stage", Activity.text.like("%Work order & advance")).order_by(Activity.created_at).all():
        times[a.lead_id] = a.created_at
    return times


def _lead_advance_at(lead, logged):
    if lead is None:
        return None
    return lead.advance_recorded_at or logged.get(lead.id) or (lead.closed_at if lead.stage == "Won" else None)


def _payment_at(p, logged):
    """When a project payment was entered: kept since 2026-12-11; before that, a project's opening "Advance" step is the lead's advance (carried
    over when it was won) or, on a project added by hand, was entered with the project itself."""
    if p.recorded_at is not None:
        return p.recorded_at
    project = p.project
    if p.position == 1 and p.label == "Advance":
        lead = project.lead
        if lead is not None and lead.advance_date == p.paid_date and lead.advance_amount == p.amount:
            return _lead_advance_at(lead, logged)
        if lead is None:
            return project.created_at
    return None


def _worker_reason(worker):
    return "Wages" if worker.employment_type in ("daily_wages", "contractor") else "Salary"


def opening_for(account):
    return AccountOpening.query.filter_by(account=account).first()


def _opening_dict(opening):
    return {"amount": float(opening.amount), "date": opening.as_of.isoformat()} if opening else None


def ledger(account, opening=None):
    """Every debit and credit that went through `account`, newest first - from the opening date on, when it has one."""
    rows = _all_rows(account)
    if opening is not None:
        since = opening.as_of.isoformat()
        rows = [r for r in rows if r["date"] is None or r["date"] >= since]
    return rows


def all_rows():
    """Every debit and credit on file, whichever account it went through - or none at all (an entry from before the account list existed has an
    older mode, or none). Self transfers are not in it: they only move money between the admin's own accounts. Each row says which account it
    used. This is what the Transactions report is built from (kohal, 2026-11-25: "every and any expense and every and any received")."""
    return _all_rows(None)


def _all_rows(account):
    """The rows of one account, or - with account None - of every account (see all_rows). The query for each kind is the same either way;
    only the "went through this account" condition is dropped."""
    rows = []
    on = lambda column: true() if account is None else column == account          # noqa: E731
    logged = _advance_times()

    for p in ProjectPayment.query.filter(on(ProjectPayment.mode), ProjectPayment.paid_date.isnot(None)).all():
        rows.append(_row("credit", p.paid_date, p.amount, "Project payment", p.project.client.name,
                         f"{p.project.code} · {p.label}", account=p.mode, at=_payment_at(p, logged)))
    # Money received against a bill raised on a project (app/billing.py): what reached the account, after the client's TDS.
    for p in ProjectBillPayment.query.filter(on(ProjectBillPayment.payment_account)).all():
        b = p.bill
        rows.append(_row("credit", p.paid_date, p.amount_received, "Bill payment", b.project.client.name,
                         f"{b.project.code} · {dict(BILL_TYPES).get(b.bill_type, 'Bill')} {b.bill_no}{' · TDS ' + _indian_money(p.tds_amount) if p.tds_amount else ''}",
                         requested_by=p.created_by.name if p.created_by else None, account=p.payment_account, at=p.created_at))
    # What a client paid over the amount billed, kept as a credit note against the bill (app/billing.py).
    for n in ProjectBillCreditNote.query.filter(on(ProjectBillCreditNote.payment_account)).all():
        b = n.bill
        rows.append(_row("credit", n.credit_note_date, n.amount, "Credit note", b.project.client.name,
                         f"{b.project.code} · {dict(BILL_TYPES).get(b.bill_type, 'Bill')} {b.bill_no} · CN {n.credit_note_no}",
                         requested_by=n.created_by.name if n.created_by else None, account=n.payment_account, at=n.created_at))
    # A won lead's advance is carried over as its project's first payment ("Advance", see projects.create_project_from_lead) and counted
    # there, so the lead's own copy only counts while the lead has no project - otherwise the same money came in twice
    # (kohal, 2026-12-11).
    for lead in Lead.query.filter(on(Lead.advance_mode), Lead.advance_amount.isnot(None), Lead.advance_date.isnot(None),
                                  ~Lead.project.has()).all():
        rows.append(_row("credit", lead.advance_date, lead.advance_amount, "Lead advance",
                         lead.company or lead.contact_name, lead.contact_name if lead.company else "", account=lead.advance_mode,
                         at=_lead_advance_at(lead, logged)))

    for p in WorkerPayment.query.filter(on(WorkerPayment.mode), WorkerPayment.paid_date.isnot(None)).all():
        rows.append(_row("debit", p.paid_date, p.amount, _worker_reason(p.worker), p.worker.name, p.label, account=p.mode, at=p.recorded_at))
    for a in SalaryAdvance.query.filter(on(SalaryAdvance.payment_account)).all():
        rows.append(_row("debit", a.given_date, a.amount, "Salary advance", a.worker.name, f"Taken back over {a.months} {'pay period' if a.unit == 'fortnight' else 'month'}{'s' if a.months != 1 else ''}",
                         requested_by=a.created_by.name if a.created_by else None, account=a.payment_account, at=a.created_at))
    for e in FoodingEntry.query.filter(FoodingEntry.kind == "allot", FoodingEntry.status == "approved", on(FoodingEntry.payment_mode)).all():
        rows.append(_row("debit", e.entry_date, e.amount, "Fooding", e.account.worker.name,
                         requested_by=e.created_by.name if e.created_by else None, approved_by=_name(e.decided_by_code), account=e.payment_mode,
                         at=e.decided_at or e.created_at))
    for t in CashTopup.query.filter(on(CashTopup.payment_mode)).all():
        rows.append(_row("debit", t.entry_date, t.amount, "Cash given for purchases", t.account.worker.name, t.note,
                         requested_by=t.created_by.name if t.created_by else None, account=t.payment_mode, at=t.created_at))
    for e in PetrolEntry.query.filter(PetrolEntry.cash_status == "paid", on(PetrolEntry.cash_mode)).all():
        rows.append(_row("debit", e.cash_decided_at or e.work_date, e.amount or Decimal("0"), "Petrol", e.user.name if e.user else "",
                         f"Ride of {e.work_date.strftime('%d %b %Y')}", requested_by=e.user.name if e.user else None,
                         approved_by=_name(e.cash_decided_by_code), account=e.cash_mode, at=e.cash_decided_at))
    for o in PetrolPayout.query.filter(PetrolPayout.status == "paid", on(PetrolPayout.payment_account)).all():
        rows.append(_row("debit", o.decided_at, o.amount_paid or Decimal("0"), "Petrol", o.user.name if o.user else "", "Petrol payment",
                         requested_by=o.user.name if o.user else None, approved_by=_name(o.decided_by_code), account=o.payment_account, at=o.decided_at))
    # A stock-in made by an admin purchase or an employee's cash purchase is not money of its own: the admin purchase is counted below, and the
    # employee paid from cash already counted as given to them. Without this the Transactions report (every account) showed each admin material
    # purchase twice - once more as "Inventory purchase" with no account (found 2026-12-11).
    from_purchases = ({i for (i,) in db.session.query(AdminPurchase.movement_id).filter(AdminPurchase.movement_id.isnot(None))}
                      | {i for (i,) in db.session.query(CashPurchase.movement_id).filter(CashPurchase.movement_id.isnot(None))})
    for m in MaterialMovement.query.filter(MaterialMovement.kind == "in", MaterialMovement.status == "approved", MaterialMovement.payment_mode == "cash",
                                           on(MaterialMovement.payment_account), MaterialMovement.id.notin_(from_purchases)).all():
        rows.append(_row("debit", m.entry_date, m.total_cost or m.amount, "Inventory purchase",
                         m.supplier.name if m.supplier else "", m.material.name,
                         requested_by=m.created_by.name if m.created_by else None, approved_by=_name(m.approved_by_code), account=m.payment_account,
                         at=m.approved_at or m.created_at))

    # A purchase bought on credit has paid nothing out of any account yet - the supplier payment that settles it is the debit.
    for p in AdminPurchase.query.filter(on(AdminPurchase.payment_account), AdminPurchase.payment_account != ON_CREDIT).all():
        rows.append(_row("debit", p.entry_date, p.amount, "Material purchase" if p.category == "material" else (p.expense_head or "Other expense"),
                         p.supplier, p.material_name, requested_by=p.created_by.name if p.created_by else None, account=p.payment_account,
                         at=p.created_at))

    # Tools and equipment the admin bought from a bank account; a project manager's came out of their cash, already counted when it was given.
    for t in ToolEntry.query.filter(ToolEntry.kind == "purchase", ToolEntry.status == "approved", on(ToolEntry.payment_account), ToolEntry.payment_account != "").all():
        rows.append(_row("debit", t.entry_date, t.amount, "Tools & equipment", t.supplier, f"{t.tool.name} x {t.qty}",
                         requested_by=t.created_by.name if t.created_by else None, approved_by=_name(t.approved_by_code), account=t.payment_account,
                         at=t.approved_at or t.created_at))

    # A part paid out of someone's allocated cash is not money of its own: it was counted when the cash was given (app/project_cash.py).
    from_cash = db.session.query(CashPurchase.commission_payment_id).filter(CashPurchase.commission_payment_id.isnot(None))
    for c in CommissionPayment.query.filter(on(CommissionPayment.payment_account), CommissionPayment.id.notin_(from_cash)).all():
        e = c.expense
        if e.kind == "expense":                         # a plain expense on a project (kohal, 2026-11-14)
            rows.append(_row("debit", c.paid_date, c.amount, "Project expense", e.person_name,
                             " · ".join(x for x in (e.project.code, e.project.title, e.category, e.note) if x), requested_by=c.created_by.name if c.created_by else None,
                             account=c.payment_account, at=c.created_at))
            continue
        rows.append(_row("debit", c.paid_date, c.amount, "Commission", e.given_to, f"{e.project.code} · {e.project.title}",
                         requested_by=c.created_by.name if c.created_by else None, account=c.payment_account, at=c.created_at))

    for p in SupplierPayment.query.filter(on(SupplierPayment.payment_account)).all():
        rows.append(_row("debit", p.entry_date, p.amount, "Supplier payment", p.supplier.name, f"{p.mode}{' · ' + p.note if p.note else ''}",
                         requested_by=p.created_by.name if p.created_by else None, account=p.payment_account, at=p.created_at))

    # Self transfers: the same row is the debit of the account it left and the credit of the one it reached.
    for t in ([] if account is None else AccountTransfer.query.filter((AccountTransfer.from_account == account) | (AccountTransfer.to_account == account)).all()):
        out = t.from_account == account
        rows.append(_row("debit" if out else "credit", t.entry_date, t.amount, "Self transfer",
                         t.to_account if out else t.from_account, t.note,
                         requested_by=t.created_by.name if t.created_by else None, transfer_id=t.id, account=account, at=t.created_at))

    # Newest first, and within a day by the time each was entered, like a bank statement (an entry with no time kept goes last in its day).
    rows.sort(key=lambda r: (r["date"] or "", r["at"] or ""), reverse=True)
    return rows


def _totals(rows, opening=None):
    credit = sum(r["amount"] for r in rows if r["kind"] == "credit")
    debit = sum(r["amount"] for r in rows if r["kind"] == "debit")
    start = float(opening.amount) if opening else 0.0
    return {"credits": round(credit, 2), "debits": round(debit, 2), "balance": round(start + credit - debit, 2), "count": len(rows),
            "opening": _opening_dict(opening)}


def _balance(account):
    opening = opening_for(account)
    return _totals(ledger(account, opening), opening)["balance"]


def _indian_money(value) -> str:
    """Rs 828898.5 -> "8,28,898.50" (Indian grouping, paise only when there are any)."""
    value = Decimal(str(value)).quantize(Decimal("0.01"))
    sign, value = ("-", -value) if value < 0 else ("", value)
    whole, paise = divmod(value, 1)
    digits = str(int(whole))
    head, tail = digits[:-3], digits[-3:]
    while len(head) > 2:
        tail = f"{head[-2:]},{tail}"
        head = head[:-2]
    grouped = f"{head},{tail}" if head else tail
    return f"{sign}{grouped}{f'.{int(paise * 100):02d}' if paise else ''}"


def spend_error(account, amount, when=None, freed=0, counted=False):
    """Why `amount` cannot be paid out of `account`, or None when it can (kohal, 2026-12-11: "the payment amount should always be [no more than] the
    current amount. bank can never go in negative balance"). Every place money leaves an account asks this before saving.

    `freed` is what the entry being changed already took out of that same account - an edit gives it back before taking the new amount; `counted`
    says the entry itself is already saved (flushed) and so already in the balance - it is added back to see what the account held without it. `when` is
    the payment's date: one dated before the account's opening date is not part of its balance, so it is not held to it. Only the admin is told how
    much the account holds (kohal: balances are the admin's alone); anyone else is only told there is not enough. Older modes that are not one of
    the accounts ("Cash", "UPI" ...) have no balance and are never refused."""
    if account not in PAYMENT_ACCOUNTS or amount is None or not current_app.config.get("ACCOUNT_BALANCE_LIMIT", True):
        return None
    amount = Decimal(str(amount))
    if amount <= 0:
        return None
    opening = opening_for(account)
    if isinstance(when, datetime):
        when = to_local(when).date()
    if when is not None and opening is not None and when < opening.as_of:
        return None
    have = Decimal(str(_totals(ledger(account, opening), opening)["balance"])) + Decimal(str(freed or 0)) + (amount if counted else 0)
    if amount <= have:
        return None
    if not g.user.is_admin:
        return f"Not enough in {account} for this payment"
    cur = settings_for_client()["currency"]
    return f"{account} has only {cur}{_indian_money(have)}" if have > 0 else f"There is no money in {account}"


@bp.get("/api/accounts/balances")
def balances():
    """What each account holds now - shown under every account picker, to the admin only (this blueprint is admin-only)."""
    openings = {o.account: o for o in AccountOpening.query.all()}
    return jsonify(balances={a: _totals(ledger(a, openings.get(a)), openings.get(a))["balance"] for a in PAYMENT_ACCOUNTS},
                   currency=settings_for_client()["currency"])


@bp.get("/accounts")
def page():
    return render_template("accounts.html")


@bp.get("/api/accounts")
def list_accounts():
    openings = {o.account: o for o in AccountOpening.query.all()}
    return jsonify(accounts=[{"name": a, **_totals(ledger(a, openings.get(a)), openings.get(a))} for a in PAYMENT_ACCOUNTS],
                   currency=settings_for_client()["currency"])


@bp.get("/api/accounts/detail")
def account_detail():
    name = request.args.get("name", "")
    if name not in PAYMENT_ACCOUNTS:
        abort(404)
    opening = opening_for(name)
    rows = ledger(name, opening)
    return jsonify(name=name, **_totals(rows, opening), entries=rows, account_names=PAYMENT_ACCOUNTS,
                   currency=settings_for_client()["currency"])


@bp.put("/api/accounts/opening")
def set_opening():
    """Set (or change) what an account held on a day. Nothing is deleted - entries before that day are only left out of the view."""
    payload = request.get_json(silent=True) or {}
    f = Fields(payload)
    f.choice("name", PAYMENT_ACCOUNTS)
    f.date("as_of")
    if f.errors.get("name") or "name" not in f.data:
        abort(404)
    amount = parse_money(payload.get("amount"), f.errors) if payload.get("amount") not in (None, "") else None
    if amount is None and "amount" not in f.errors:
        f.errors["amount"] = "Enter the opening balance (0 if it was empty)"
    if not f.data.get("as_of") and "as_of" not in f.errors:
        f.errors["as_of"] = "Pick the day this balance was true"
    elif f.data.get("as_of") and f.data["as_of"] > today_local():
        f.errors["as_of"] = "That day hasn't happened yet"
    if f.errors:
        return jsonify(error="Check the highlighted fields.", fields=f.errors), 422
    opening = opening_for(f.data["name"]) or AccountOpening(account=f.data["name"])
    opening.amount, opening.as_of, opening.updated_by_code = amount, f.data["as_of"], g.user.code
    db.session.add(opening)
    db.session.commit()
    return jsonify(ok=True, opening=_opening_dict(opening))


@bp.post("/api/accounts/transfers")
def add_transfer():
    payload = request.get_json(silent=True) or {}
    f = Fields(payload)
    f.choice("from_account", PAYMENT_ACCOUNTS)
    f.choice("to_account", PAYMENT_ACCOUNTS)
    f.date("entry_date")
    f.text("note", 200)
    for name, label in (("from_account", "Choose the account to take it from"), ("to_account", "Choose the account to put it in")):
        if name not in f.data and name not in f.errors:
            f.errors[name] = label
        elif f.errors.get(name):
            f.errors[name] = label
    amount = parse_money(payload.get("amount"), f.errors) if payload.get("amount") not in (None, "") else None
    if amount is None and "amount" not in f.errors:
        f.errors["amount"] = "Enter the amount"
    elif amount is not None and amount <= 0:
        f.errors["amount"] = "Enter an amount greater than 0"
    if not f.errors and f.data["from_account"] == f.data["to_account"]:
        f.errors["to_account"] = "Pick a different account to move it to"
    if not f.errors:
        have = Decimal(str(_balance(f.data["from_account"])))
        if amount > have:
            shown = f"{have:,.2f}".rstrip("0").rstrip(".")
            f.errors["amount"] = f"Only {settings_for_client()['currency']}{shown} in {f.data['from_account']}" if have > 0                 else f"There is no money in {f.data['from_account']}"
    if f.errors:
        return jsonify(error="Check the highlighted fields.", fields=f.errors), 422
    t = AccountTransfer(from_account=f.data["from_account"], to_account=f.data["to_account"], amount=amount,
                        note=f.data.get("note", ""), entry_date=f.data.get("entry_date") or today_local(),
                        created_by_code=g.user.code)
    db.session.add(t)
    db.session.commit()
    return jsonify(ok=True, id=t.id), 201


@bp.delete("/api/accounts/transfers/<int:transfer_id>")
def delete_transfer(transfer_id):
    t = db.session.get(AccountTransfer, transfer_id)
    if t is None:
        abort(404)
    db.session.delete(t)
    db.session.commit()
    return jsonify(ok=True)
