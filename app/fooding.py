"""Fooding: a food (and now any) allowance (kohal, 2026-10-18: "the admin or accountant will alot some
money to the daily wages employee. 200 rs per day should be deducted daily for food automatically unless
admin or accountant pauses that feature"; later the same day: "now there are salaried employees which can
be on 200rs fooding thing... a check mark... named 'fooding?'"). Not a module - nothing here is gated by
app/modules.py's check_module, since who may use it isn't a role-level thing (see auth.can_manage_fooding)
or depends on a personal HR detail (Worker.fooding_eligible) that cuts across roles, not a service every
role either has or doesn't.

Two audiences share one page, /fooding - same shape as /attendance's own team_only split (app/attendance.py):
- The admin or accountant allots money and pauses/resumes, for everyone fooding_eligible (kohal, 2026-10-18:
  "dude, fooding should open its own page!" - this used to only be a block on the Me hub, not a page).
- Someone fooding_eligible sees their own balance - allotted, remaining, and the ₹200/day note, or "Paused"
  - reached from a tile on their own Me hub, alongside /wages (see app/wages.py), which stays daily-wage
  only (a salaried person already has their own pay on file; it's only the fooding wallet they can opt
  onto, not day-rate tracking).

fooding_eligible is just Worker.fooding_opt_in now (kohal, 2026-10-18: "should be automatically on for
daily wages and off for others. their might be plans to remove the fooding option completely") - daily
wages only sets that checkbox's starting point in the Edit form (see people.js), it's no longer baked into
eligibility here, so removing fooding later is just removing the field, not also untangling it from
employment_type. See migrations/versions/a3c7e1f9d548_fooding_opt_in_backfill.py for the one-time backfill
this needed so an already-eligible daily-wage worker didn't silently lose it when this shipped.

See FoodingAccount in app/models.py for how the running balance is kept current without a scheduled job."""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, g, jsonify, render_template, request

from .accounts import spend_error
from .constants import PAYMENT_ACCOUNTS
from .auth import can_manage_fooding
from .extensions import db
from .models import FoodingAccount, FoodingDeduction, FoodingEntry, Worker, settings_for_client, utcnow
from .timeutil import today_local
from .validation import api_errors

bp = Blueprint("fooding", __name__)
api_errors(bp)

# How fooding money changed hands (kohal, 2026-10-18: "add mode of payment option as well. shld be cash,
# online/UPI") - a fixed pair, not the general PAYMENT_MODES list (Cheque/Bank transfer/Other don't apply
# to handing cash or a UPI transfer to someone in person).
PAYMENT_MODES = tuple(PAYMENT_ACCOUNTS)       # the same accounts as everywhere else (kohal, 2026-10-31)

# What an employee's own expense (and cash given to them out of their wallet) is recorded as paid from (kohal,
# 2026-11-02: "the source has to be his fooding budget and not these accounts") - not one of the admin's accounts.
FOODING_SOURCE = "Fooding balance"


def _manage_only():
    if not can_manage_fooding(g.user):
        abort(403, "Only the admin or accountant can manage fooding.")


def own_worker():
    """The Worker row standing in for the signed-in person, if any - see auth.sync_worker_for_user. None
    for the admin, and for anyone who's never actually signed in to get one made."""
    return Worker.query.filter_by(user_code=g.user.code).first()


def _fooding_eligible_or_404(worker_id):
    worker = db.session.get(Worker, worker_id)
    if worker is None or not worker.fooding_eligible:
        abort(404)
    return worker


def _fooding_eligible_query():
    """Every Worker who belongs on the fooding wallet (Worker.fooding_eligible) - a query, not the Python
    property, since this drives a list."""
    return Worker.query.filter(Worker.fooding_opt_in.is_(True))


def account_for(worker, *, create=False):
    """This worker's fooding account, settled up to today (see FoodingAccount.settle) - None if they've
    never been allotted anything and `create` wasn't asked for. Caller still needs to commit."""
    account = worker.fooding_account
    if account is None:
        if not create:
            return None
        # Every field explicit, not left to the column defaults - those only apply at flush/INSERT, and
        # settle() right below (and the += in allot(), right after this returns) need real values before
        # this is ever flushed.
        account = FoodingAccount(worker=worker, anchor_date=date.today(),
                                  allotted_total=Decimal("0"), deducted_total=Decimal("0"), is_paused=False)
        db.session.add(account)
    account.settle()
    raise_auto_topup(account)
    return account


def raise_auto_topup(account):
    """Ask the admin for more when the balance can no longer pay a day's food (kohal, 2026-11-02: "only if fooding is
    <200, it should raise auto request for 1500rs ... only admin can approve this and send money"). One at a time, only
    for someone who has been funded before (a brand new account is not "running low"), and not while paused (nothing
    is being deducted). It has no person behind it (created_by_code is None) - see _decide_request for who may decide
    it. Nothing runs on a schedule here, so it appears the next time the account is read."""
    if account.is_paused or not account.funded or account.remaining >= FoodingAccount.DAILY_AMOUNT:
        return
    if any(e.kind == "allot" and e.status == "pending" for e in account.entries):
        return
    db.session.add(FoodingEntry(account=account, kind="allot", amount=FoodingAccount.AUTO_TOPUP, payment_mode="",
                                purpose=FoodingEntry.AUTO_PURPOSE, status="pending", entry_date=today_local(),
                                created_by_code=None))


def _approved(entries):
    """What actually happened to the balance - an allotment still waiting for approval (or turned down) is not
    part of anyone's register. Anything from before the account's starting date is left out too (see set_opening)."""
    return [e for e in entries if e.status == "approved" and e.account.counts(e.entry_date)]


def set_opening(worker, amount: Decimal, as_of: date):
    """Give this person's fooding a starting balance and date (kohal, 2026-11-13) - the balance was `amount` at the start of
    `as_of`, and the app counts everything from that day on: money credited and spent on or after it, and the daily food from
    that day to today. Like an account's opening balance nothing is deleted - earlier entries and days stay on record and are
    only left out of the balance and the register. The totals are worked out again from what is on record, so saving again
    (another amount or day) gives the same answer as saving it first time. Days with no daily-food row between `as_of` and the
    first one on record are filled in, since they were never stored; later gaps are left alone, they are paused days.
    Caller commits."""
    account = account_for(worker, create=True)
    account.opening_amount, account.opening_date = amount, as_of
    if not account.is_paused:
        recorded = {d.day for d in account.deductions}
        first = min((d for d in recorded if d >= as_of), default=account.anchor_date + timedelta(days=1))
        day = as_of
        while day < first and day <= account.anchor_date:
            if day not in recorded:
                account.deductions.append(FoodingDeduction(day=day, amount=FoodingAccount.DAILY_AMOUNT))
            day += timedelta(days=1)
    counted = [e for e in account.entries if e.status == "approved" and e.entry_date >= as_of]
    account.allotted_total = amount + sum((e.amount for e in counted if e.kind == "allot"), Decimal("0"))
    account.deducted_total = (sum((e.amount for e in counted if e.kind == "expense"), Decimal("0"))
                              + sum((d.amount for d in account.deductions if d.day >= as_of), Decimal("0")))
    return account


def _empty_dict(worker):
    """Same shape as FoodingAccount.to_dict(), for a daily-wage worker nobody has allotted anything to
    yet - nothing to settle, so no need to actually create a row just to answer a GET."""
    return {
        "worker_id": worker.id, "worker_name": worker.name, "allotted_total": 0.0, "deducted_total": 0.0,
        "remaining": 0.0, "is_paused": False, "daily_amount": float(FoodingAccount.DAILY_AMOUNT),
        "opening_amount": None, "opening_date": None,
    }


# ---------- the page itself, same split as /attendance's team_only ----------

@bp.get("/fooding")
def page():
    if can_manage_fooding(g.user):
        return render_template("fooding.html", page_title="Fooding", mode="manage")
    worker = own_worker()
    if worker is None or not worker.fooding_eligible:
        abort(403, "Fooding is only for daily-wage or fooding-eligible employees.")
    return render_template("fooding.html", page_title="Fooding", mode="own")


@bp.get("/api/fooding/me")
def my_fooding():
    worker = own_worker()
    if worker is None or not worker.fooding_eligible:
        abort(403, "Fooding is only for daily-wage or fooding-eligible employees.")
    account = account_for(worker)
    db.session.commit()
    return jsonify(fooding=account.to_dict() if account else _empty_dict(worker),
                   entries=[e.to_dict() for e in _approved(account.entries)] if account else [],
                   requests=_own_expense_requests(account), payment_modes=list(PAYMENT_MODES),
                   currency=settings_for_client()["currency"])


def _own_expense_requests(account):
    """The person's expenses still waiting for the admin, and the ones turned down - everything else is in `entries`."""
    if account is None:
        return []
    return [e.to_dict() for e in account.entries if e.kind == "expense" and e.status in ("pending", "rejected")]


def _amount_and_mode(payload, *, balance_cap=None):
    """amount (a positive Decimal, optionally capped at balance_cap - "only X remaining") and payment_mode
    (one of PAYMENT_MODES) from the request - shared by allot and the worker's own expense entry. Returns
    (amount, payment_mode, errors)."""
    errors = {}
    try:
        amount = Decimal(str(payload.get("amount")))
    except (InvalidOperation, TypeError, ValueError):
        amount = None
    if amount is None or not amount.is_finite() or amount <= 0:
        errors["amount"] = "Enter an amount greater than 0"
        amount = None
    elif balance_cap is not None and amount > balance_cap:
        errors["amount"] = f"Only {balance_cap} remaining" if balance_cap > 0 else "You have nothing left in your fooding balance"
        amount = None
    elif amount is not None:
        amount = amount.quantize(Decimal("0.01"))
    mode = payload.get("payment_mode")
    if mode not in PAYMENT_MODES:
        errors["payment_mode"] = "Choose how it was paid"
    return amount, mode, errors


@bp.post("/api/fooding/me/expenses")
def add_my_expense():
    """A daily-wage worker spending some of their own fooding balance on something other than the
    automatic daily food deduction (kohal, 2026-10-18: "the daily wages employee can also use the money for
    travelling or for any reason... the amount, how was it paid and for what was it used") - capped at
    what's actually left, same as the admin can't approve a stock issue past what's in stock.

    It is only a request until the admin approves it (kohal, 2026-12-12: "the fooding amount is getting misused. if the
    fooding amount is used for something other than fooding then it should go to admin approval") - nothing comes off
    the balance yet, but what is already waiting is counted against it, so the same money can't be asked for twice."""
    worker = own_worker()
    if worker is None or not worker.fooding_eligible:
        abort(403, "Fooding is only for daily-wage or fooding-eligible employees.")
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    account = account_for(worker, create=True)
    waiting = sum((e.amount for e in account.entries if e.kind == "expense" and e.status == "pending"), Decimal("0"))
    amount, _mode, errors = _amount_and_mode(payload, balance_cap=max(account.remaining - waiting, Decimal("0")))
    errors.pop("payment_mode", None)            # no account to pick - it always comes out of their own balance
    mode = FOODING_SOURCE
    purpose = str(payload.get("purpose") or "").strip()[:200]
    if not purpose:
        errors.setdefault("purpose", "Say what it was for")
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    db.session.add(FoodingEntry(account=account, kind="expense", amount=amount, payment_mode=mode, status="pending",
                                 purpose=purpose, entry_date=today_local(), created_by_code=g.user.code))
    db.session.commit()
    return jsonify(fooding=account.to_dict(), entries=[e.to_dict() for e in _approved(account.entries)],
                   requests=_own_expense_requests(account)), 201


@bp.post("/api/fooding/me/expenses/<int:entry_id>/cancel")
def cancel_my_expense(entry_id):
    """Take back an expense that is still waiting for the admin."""
    worker = own_worker()
    if worker is None or not worker.fooding_eligible:
        abort(403, "Fooding is only for daily-wage or fooding-eligible employees.")
    entry = db.session.get(FoodingEntry, entry_id)
    if entry is None or entry.kind != "expense" or entry.account.worker_id != worker.id:
        abort(404)
    if entry.status != "pending":
        abort(409, "This expense has already been decided.")
    entry.status = "cancelled"
    entry.decided_by_code = g.user.code
    entry.decided_at = utcnow()
    db.session.commit()
    account = entry.account
    return jsonify(fooding=account.to_dict(), entries=[e.to_dict() for e in _approved(account.entries)],
                   requests=_own_expense_requests(account))


# ---------- admin/accountant management ----------

@bp.get("/api/fooding")
def list_fooding():
    _manage_only()
    workers = _fooding_eligible_query().order_by(Worker.name).all()
    accounts = {w.id: account_for(w) for w in workers}
    rows = [accounts[w.id].to_dict() if accounts[w.id] else _empty_dict(w) for w in workers]
    db.session.commit()
    return jsonify(workers=rows, daily_amount=float(FoodingAccount.DAILY_AMOUNT),
                   payment_modes=list(PAYMENT_MODES), currency=settings_for_client()["currency"])


def _daily_food(account, auto):
    """Every day the automatic food deduction was taken, newest first, as {date, amount, estimated}.

    Days taken since FoodingDeduction existed are exact. Anything taken before that (`auto` less what is recorded)
    wasn't stored per day, so it is rebuilt: from the day after each allotment, DAILY_AMOUNT a day while there was
    money, until that earlier total is used up. Pauses weren't recorded either, so these are marked estimated."""
    deductions = [d for d in account.deductions if account.counts(d.day)]
    rows = [{"date": d.day.isoformat(), "amount": float(d.amount), "estimated": False} for d in deductions]
    earlier = auto - sum((d.amount for d in deductions), Decimal("0"))
    if earlier > 0:
        allots = sorted(((e.decided_at.date() if e.decided_at else e.entry_date), e.amount)
                        for e in account.entries if e.kind == "allot" and e.status == "approved")
        first_recorded = min((d.day for d in deductions), default=None)
        end = (first_recorded or today_local() + timedelta(days=1)) - timedelta(days=1)
        balance, i = Decimal("0"), 0
        day = allots[0][0] if allots else end
        while earlier > 0 and day <= end:
            take = min(FoodingAccount.DAILY_AMOUNT, balance, earlier)      # what was there before today's allotments
            if take > 0:
                rows.append({"date": day.isoformat(), "amount": float(take), "estimated": True})
                balance -= take
                earlier -= take
            while i < len(allots) and allots[i][0] <= day:                 # money allotted today is first used tomorrow
                balance += allots[i][1]
                i += 1
            day += timedelta(days=1)
        if earlier > 0:                                 # could not be placed on a day - keep the total honest
            rows.append({"date": None, "amount": float(earlier), "estimated": True})
    return sorted(rows, key=lambda r: r["date"] or "", reverse=True)


@bp.get("/api/fooding/<int:worker_id>")
def register(worker_id):
    """One person's fooding register (kohal, 2026-10-27: "when clicking on one daily wages person, it should
    show credited, spent with date, who credited just like a register") - every top-up and every expense,
    newest first, each with its date, how it was paid and who entered it, plus how much the automatic daily
    deduction has taken so far (the account's deductions less the expenses someone logged)."""
    _manage_only()
    worker = _fooding_eligible_or_404(worker_id)
    account = account_for(worker)
    db.session.commit()
    entries = _approved(account.entries) if account else []
    spent = sum((e.amount for e in entries if e.kind == "expense"), Decimal("0"))
    auto = (account.deducted_total - spent) if account else Decimal("0")
    return jsonify(fooding=account.to_dict() if account else _empty_dict(worker),
                   entries=[e.to_dict() for e in entries], auto_deducted=float(max(auto, Decimal("0"))),
                   daily_food=_daily_food(account, max(auto, Decimal("0"))) if account else [],
                   payment_modes=list(PAYMENT_MODES), currency=settings_for_client()["currency"])


@bp.post("/api/fooding/<int:worker_id>/allot")
def allot(worker_id):
    """Add to what's already allotted (kohal's own answer, 2026-10-18: a top-up adds to the remaining
    balance, it doesn't replace it) - creates the account on the very first allotment. Records how it was
    paid (kohal: "add mode of payment option as well") as its own FoodingEntry, not just a total."""
    _manage_only()
    worker = _fooding_eligible_or_404(worker_id)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    amount, mode, errors = _amount_and_mode(payload)
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    # Not added to the balance yet - it is a request that the other of admin / accountant has to approve
    # (kohal, 2026-10-27: "if admin gives, accountant can approve or vice versa"). See approve_request below.
    account = account_for(worker, create=True)
    entry = FoodingEntry(account=account, kind="allot", amount=amount, payment_mode=mode, status="pending",
                          entry_date=today_local(), created_by_code=g.user.code)
    db.session.add(entry)
    db.session.commit()
    return jsonify(fooding=account.to_dict(), request=entry.to_dict())


# ---------- allotment requests: the other of admin / accountant approves ----------

def _request_or_404(entry_id):
    entry = db.session.get(FoodingEntry, entry_id)
    if entry is None or entry.kind != "allot":
        abort(404)
    return entry


@bp.get("/api/fooding/requests")
def list_requests():
    """Active requests (waiting for the other person) and the history of every one decided since (kohal,
    2026-10-27: "a subtab or request in fooding tab where one can see active request and history")."""
    _manage_only()
    # Catch every account up to today first, so a balance that has just run low has its automatic request in the list.
    for w in _fooding_eligible_query().all():
        account_for(w)
    db.session.commit()
    pending = (FoodingEntry.query.filter_by(kind="allot", status="pending")
               .order_by(FoodingEntry.created_at).all())
    history = (FoodingEntry.query.filter(FoodingEntry.kind == "allot", FoodingEntry.status != "pending")
               .order_by(db.func.coalesce(FoodingEntry.decided_at, FoodingEntry.created_at).desc(), FoodingEntry.id.desc()).limit(200).all())
    rows = []
    for e in pending:
        d = e.to_dict()
        # Someone else asked - this person may decide; the app's own top-up request is the admin's alone.
        d["can_decide"] = g.user.is_admin
        d["is_mine"] = e.created_by_code == g.user.code
        # Who the money goes to, for opening a payment app already filled in (kohal, 2026-11-02).
        d["payee"] = {"upi_id": e.account.worker.upi_id or "", "phone": e.account.worker.phone or ""}
        rows.append(d)
    return jsonify(pending=rows, history=[e.to_dict() for e in history], payment_modes=list(PAYMENT_MODES),
                   currency=settings_for_client()["currency"])


def _decide_request(entry_id, status):
    _manage_only()
    # Only the admin approves or rejects (kohal, 2026-11-02: "for all the cash approvals ... only admin can approve it
    # since only admin can open the phonepe app and pay through the bank accounts"). That includes a request the
    # admin made themselves - there is no longer a second person to hand it to.
    if not g.user.is_admin:
        abort(403, "Only the admin can approve or reject fooding money - it is paid out through the bank accounts.")
    entry = _request_or_404(entry_id)
    if entry.status != "pending":
        abort(409, "This request has already been decided.")
    if status == "approved":
        # The approver says which account the money is debited from (kohal, 2026-10-31); the one it was asked
        # from is the starting point, used as is when nothing is sent.
        payload = request.get_json(silent=True) if request.is_json else None
        mode = payload.get("payment_mode") if isinstance(payload, dict) and payload.get("payment_mode") else entry.payment_mode
        if mode not in PAYMENT_MODES:
            return jsonify(error="Choose the account the money is paid from", fields={"payment_mode": "Choose the account the money is paid from"}), 422
        if short := spend_error(mode, entry.amount):
            return jsonify(error=short, fields={"payment_mode": short}), 422
        entry.payment_mode = mode
        account = account_for(entry.account.worker, create=True)
        account.allotted_total += entry.amount
        entry.entry_date = today_local()              # the day the money was actually credited
    entry.status = status
    entry.decided_by_code = g.user.code
    entry.decided_at = utcnow()
    db.session.commit()
    return jsonify(request=entry.to_dict())


@bp.post("/api/fooding/requests/<int:entry_id>/approve")
def approve_request(entry_id):
    return _decide_request(entry_id, "approved")


@bp.post("/api/fooding/requests/<int:entry_id>/reject")
def reject_request(entry_id):
    return _decide_request(entry_id, "rejected")


# ---------- expenses an employee logged: only the admin approves them ----------

def _expense_or_404(entry_id):
    entry = db.session.get(FoodingEntry, entry_id)
    if entry is None or entry.kind != "expense":
        abort(404)
    return entry


@bp.get("/api/fooding/expenses")
def list_expenses():
    """The Approvals subtab (kohal, 2026-12-12): what employees spent from their fooding balance on something other than the
    daily food, waiting for the admin, and the history of every one decided since. Expenses the app itself recorded (cash
    handed over for purchases) are approved when made and are not in here."""
    _manage_only()
    pending = (FoodingEntry.query.filter_by(kind="expense", status="pending").order_by(FoodingEntry.created_at).all())
    history = (FoodingEntry.query.filter(FoodingEntry.kind == "expense", FoodingEntry.status.in_(("approved", "rejected", "cancelled")),
                                         FoodingEntry.decided_at.isnot(None))
               .order_by(FoodingEntry.decided_at.desc(), FoodingEntry.id.desc()).limit(200).all())
    rows = []
    for e in pending:
        account_for(e.account.worker)                        # bring the balance up to today before showing it
        d = e.to_dict()
        d["can_decide"] = g.user.is_admin
        d["remaining"] = float(e.account.remaining)
        rows.append(d)
    db.session.commit()
    return jsonify(pending=rows, history=[e.to_dict() for e in history], currency=settings_for_client()["currency"])


def _decide_expense(entry_id, status):
    if not g.user.is_admin:
        abort(403, "Only the admin can approve or reject an expense from a fooding balance.")
    entry = _expense_or_404(entry_id)
    if entry.status != "pending":
        abort(409, "This expense has already been decided.")
    if status == "approved":
        account = account_for(entry.account.worker, create=True)
        account.deducted_total += entry.amount                # only now does it come off the balance
    entry.status = status
    entry.decided_by_code = g.user.code
    entry.decided_at = utcnow()
    db.session.commit()
    return jsonify(expense=entry.to_dict())


@bp.post("/api/fooding/expenses/<int:entry_id>/approve")
def approve_expense(entry_id):
    return _decide_expense(entry_id, "approved")


@bp.post("/api/fooding/expenses/<int:entry_id>/reject")
def reject_expense(entry_id):
    return _decide_expense(entry_id, "rejected")


@bp.post("/api/fooding/requests/<int:entry_id>/cancel")
def cancel_request(entry_id):
    """Whoever made a request can take it back while it is still waiting."""
    _manage_only()
    entry = _request_or_404(entry_id)
    if entry.status != "pending":
        abort(409, "This request has already been decided.")
    if entry.created_by_code != g.user.code:
        abort(403, "Only whoever made the request can withdraw it.")
    entry.status = "cancelled"
    entry.decided_by_code = g.user.code
    entry.decided_at = utcnow()
    db.session.commit()
    return jsonify(request=entry.to_dict())


def _set_paused(worker_id, paused):
    _manage_only()
    worker = _fooding_eligible_or_404(worker_id)
    account = account_for(worker, create=True)
    account.is_paused = paused
    db.session.commit()
    return jsonify(fooding=account.to_dict())


@bp.post("/api/fooding/<int:worker_id>/pause")
def pause(worker_id):
    return _set_paused(worker_id, True)


@bp.post("/api/fooding/<int:worker_id>/resume")
def resume(worker_id):
    return _set_paused(worker_id, False)
