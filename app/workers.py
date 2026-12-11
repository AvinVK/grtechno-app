"""Employee management: field workers and office staff who don't sign in to the app, tracked instead from
the WhatsApp group each marks their attendance in. Grouped by role - the same roles table Users & roles
uses (minus 'admin') - rather than the old manpower/staff split (see Worker.category in models.py for why
that split still exists in the database but not here). Attendance still only arrives through the WhatsApp
import; every employee itself comes from either that import or from being added as a User in Users & roles
(see app/auth.py sync_worker_for_user) - there's no separate "add employee" here any more.

Gated by the "workforce" module (app/modules.py), same as any other service - look-only for a role with
read but not write access there (Accountant, Office Assistant: can't add, edit, remove, or change roles);
everyone else who has it at all, and the real admin always, has both.

Two pages share one script (people.js): "Employee management" (who's where, and the last week at a
glance - reached from Me - Manage) and "Attendance sheet" (everyone ranked by attendance, lowest first,
with each person's full day-by-day record - reached from a "Sheet" link on the Attendance page itself,
app/attendance.py, kohal, 2026-10-20: wanted the two attendance views reachable from one place instead of
this one buried under Me - Manage). The older per-category JSON APIs (/api/workers, /api/staff) are kept
exactly admin-only as they were - they still use category, not role_key, since Leads relies on them
server-side, not through a browser session (see app/api.py)."""

import re
from datetime import date, timedelta

from flask import Blueprint, g, jsonify, redirect, render_template, request
from sqlalchemy import func
from werkzeug.exceptions import HTTPException, abort

from .accounts import spend_error
from .constants import ACCEPTED_PAYMENT_MODES, PAYMENT_MODES
from .extensions import db
from .holidays import HolidayBook
from .models import Attendance, Role, User, Worker, WorkerAttendance, WorkerPayment, keep_recorded_at, schedule_changes, settings_for_client
from .modules import can_write, check_module, has_module
from .timeutil import today_local
from .validation import Fields, parse_money

UPI_ID = re.compile(r"^[A-Za-z0-9._\-]{2,64}@[A-Za-z][A-Za-z0-9]{1,30}$")

EMPLOYMENT_TYPES = ("regular", "daily_wages", "contractor")

WINDOW_DAYS = 14           # how many days back the one-off WhatsApp import covers; shown next to each count
PERIOD_DAYS = 30           # the Attendance sheet looks back at most this far from the last day with data
RECORD_MAX_DAYS = 366      # one person's own record starts at their joining date, but never more than a year back
WEEK_DAYS = 7              # the "last week" dots on Employee management
UNASSIGNED = "unassigned"  # the group key for a worker with no role_key yet

bp = Blueprint("workers", __name__, url_prefix="/api/workers")            # Manpower's JSON API
page_bp = Blueprint("workers_page", __name__)                             # the pages
staff_bp = Blueprint("staff", __name__, url_prefix="/api/staff")          # Staff's JSON API
workforce_bp = Blueprint("workforce", __name__, url_prefix="/api/workforce")   # what the two pages read


@bp.errorhandler(HTTPException)
@staff_bp.errorhandler(HTTPException)
@workforce_bp.errorhandler(HTTPException)
def json_error(err):
    return jsonify(error=err.description or err.name), err.code


@bp.before_request
@staff_bp.before_request
def admin_only():
    # The older per-category APIs (/api/workers, /api/staff) aren't part of the role-based access rollout -
    # Leads is the only thing that reads them, server-side, not through a browser session, so they stay
    # exactly as locked down as they always were.
    if not g.user or not g.user.is_admin:
        abort(403, "Only the admin can do this.")


@workforce_bp.before_request
def _workforce_access():
    # Everyone with the "workforce" module can look (Accountant, Office Assistant); changing anything
    # needs write access too (everyone else who has the module at all, plus the real admin always).
    check_module("workforce", write=request.method != "GET")


@page_bp.before_request
def _page_access():
    check_module("workforce")


@page_bp.get("/workforce")
def workforce_page():
    # Hiding Edit/Remove for a look-only role (Accountant, Office Assistant) is just so the buttons aren't
    # there to tap in the first place - the API enforces this regardless (see _workforce_access above).
    return render_template("people.html", mode="roster", page_title="Employee management",
                            can_write=can_write(g.user, "workforce"))


@page_bp.get("/attendance-sheet")
def sheet_page():
    # A link back to Today's attendance (app/attendance.py, which now also folds this page's own top list
    # in as an "Attendance register" subtab - kohal, 2026-10-20) - this page stays reachable on its own for
    # its direct URL and a person's full day-by-day record, just no longer from Me - Manage.
    return render_template("people.html", mode="sheet", page_title="Attendance sheet",
                            can_write=can_write(g.user, "workforce"),
                            can_see_attendance=has_module(g.user, "attendance"))


# The separate Manpower list and Staff list pages were folded into Employee management; old links still land.
@page_bp.get("/workers")
def page():
    return redirect("/workforce#manpower")


@page_bp.get("/staff")
def staff_page():
    return redirect("/workforce#staff")


# ---------- per-category APIs (unchanged) ----------

def _summary(worker: Worker) -> dict:
    return {**worker.to_dict(), "days_present": len(worker.attendance), "window_days": WINDOW_DAYS}


def _list(category):
    workers = Worker.query.filter_by(category=category).order_by(Worker.name).all()
    return jsonify(workers=[_summary(w) for w in workers], window_days=WINDOW_DAYS)


def _detail(category, worker_id):
    worker = Worker.query.filter_by(id=worker_id, category=category).first()
    if worker is None:
        abort(404)
    return jsonify(worker=worker.to_dict(), attendance=[a.to_dict() for a in worker.attendance], window_days=WINDOW_DAYS)


@bp.get("")
def list_workers():
    return _list("manpower")


@bp.get("/<int:worker_id>")
def get_worker(worker_id):
    return _detail("manpower", worker_id)


@staff_bp.get("")
def list_staff():
    return _list("staff")


@staff_bp.get("/<int:worker_id>")
def get_staff(worker_id):
    return _detail("staff", worker_id)


# ---------- Employee management, and the Attendance sheet ----------

def _period():
    """The days the Attendance sheet counts: up to the last day any attendance was recorded (never past
    today), at most PERIOD_DAYS long. Data arrives two ways - the older WhatsApp import (WorkerAttendance)
    and a linked User's own self-check-in (Attendance, approved only) - so the window is the union of
    whichever of the two has anything at all (kohal, 2026-10-16: a person with only self-check-in data and
    no WorkerAttendance rows at all used to get no period, so their own real days never showed in their
    popup, even though the roster's week dots - on a fixed 7-day window, not this one - already had them).
    days after data_until are "no data yet", never absent. None when there is no data from either source."""
    wa_first, wa_last = db.session.query(func.min(WorkerAttendance.work_date), func.max(WorkerAttendance.work_date)).one()
    att_first, att_last = (db.session.query(func.min(Attendance.work_date), func.max(Attendance.work_date))
                            .filter(Attendance.status == "approved").one())
    lasts = [d for d in (wa_last, att_last) if d is not None]
    if not lasts:
        return None, None
    first = min(d for d in (wa_first, att_first) if d is not None)
    last = max(lasts)
    end = min(last, date.today())
    return (max(first, end - timedelta(days=PERIOD_DAYS - 1)), end), last


def _own_start(worker, start):
    """Nobody is counted absent from before they first turned up."""
    return max(start, worker.first_seen) if worker.first_seen else start


def _attendance_records(worker, start, end):
    """One person's attendance in [start, end], combining the older WhatsApp-import rows (WorkerAttendance)
    with a linked User's own self-check-in (app/attendance.py, approved only - kohal, 2026-10-16: the same
    gap as _person_row's week dots, now in the person popup/full record too) - the WhatsApp import wins for
    a day both happen to cover, same as everywhere else that's the primary source. A self-check-in day's
    several sessions (a lunch break, a second site) are folded into one row, with their hours summed, so
    this still reads as "one day" the way WorkerAttendance always has."""
    by_day = {}
    for a in worker.attendance:
        if start <= a.work_date <= end:
            by_day[a.work_date] = {**a.to_dict(), "source": "recorded"}
    if worker.user_code:
        self_rows = (Attendance.query
                     .filter_by(user_code=worker.user_code, status="approved")
                     .filter(Attendance.work_date >= start, Attendance.work_date <= end)
                     .order_by(Attendance.work_date, Attendance.check_in_at).all())
        for day in {r.work_date for r in self_rows} - set(by_day):
            sessions = [r for r in self_rows if r.work_date == day]
            hours = [s.hours for s in sessions if s.hours is not None]
            row = sessions[0].to_dict()
            row["hours"] = round(sum(hours), 1) if hours else None
            # Self-check-in has no "someone said they were absent" concept the way WorkerAttendance does -
            # a row only exists because they checked in, so "approved" (this function's own filter) always
            # means "present" here, not the approval status verbatim.
            row["status"] = "present"
            row["source"] = "app"                 # their own check-in: the record's toggle leaves it alone
            by_day[day] = row
    return [by_day[d] for d in sorted(by_day)]


def works_sundays(worker) -> bool:
    """Daily wages and contractors work every day of the week and are paid only for the days they work (kohal, 2026-11-09: "no sunday
    off") - Sunday is a day off for everyone else."""
    return worker.employment_type in ("daily_wages", "contractor")


def _day_status(day, present, worker, data_until, today, checked_in_now, off=()):
    # "live" wins over the WhatsApp import's own present/absent for today specifically - someone with an
    # open session right now (see app/attendance.py) is obviously present, whatever the import otherwise
    # shows or hasn't caught up to yet.
    if day == today and checked_in_now:
        return "live"
    if day in present:
        return "present"
    if data_until is None or day > data_until or (worker.first_seen and day < worker.first_seen):
        return "none"
    # A holiday the admin declared (and picked them for, if they are on a day rate): a paid day, never absent (kohal, 2026-11-10).
    if day in off:
        return "holiday"
    # Sunday is the weekly day off (kohal, 2026-11-08: "it shows absent for sundays, sundays are off anyways, dont show that").
    if day.weekday() == 6 and not works_sundays(worker):
        return "off"
    return "absent"


def _person_row(worker, period, data_until, today, book):
    present = {a.work_date for a in worker.attendance if a.status == "present"}
    # A Worker linked to a User (see app/auth.py sync_worker_for_user) also counts a day present from their
    # own self-check-in (app/attendance.py) - only once it's approved (kohal, 2026-10-16: a pending one
    # isn't a verified day's work yet, same rule as everywhere else that counts attendance), not just from
    # the older WhatsApp import above. A day either source has is present; neither has to agree alone.
    if worker.user_code:
        present |= {a.work_date for a in
                    Attendance.query.filter_by(user_code=worker.user_code, status="approved").all()}
    # Whether that same User currently has an open self-check-in session, right now.
    checked_in_now = bool(worker.user_code) and (
        Attendance.query.filter_by(user_code=worker.user_code, work_date=today, check_out_at=None).first() is not None
    )
    latest = next((a for a in worker.attendance if a.status == "present"), None)   # attendance is newest first
    deployed = None
    if latest:
        deployed = {
            "date": latest.work_date.isoformat(), "project_code": latest.project.code if latest.project else None,
            "project_title": latest.project.title if latest.project else None,
            "map_url": (WorkerAttendance._map_url(latest.check_in_lat, latest.check_in_lng)
                        or WorkerAttendance._map_url(latest.check_out_lat, latest.check_out_lng)),
        }
    # Today first (kohal, 2026-10-16) - most recent day leftmost, not buried at the end.
    off = book.days(worker)
    week = []
    for back in range(WEEK_DAYS):
        day = today - timedelta(days=back)
        week.append({"date": day.isoformat(), "status": _day_status(day, present, worker, data_until, today, checked_in_now, off)})

    days = present_days = 0
    if period:
        start, end = _own_start(worker, period[0]), period[1]
        in_range = [start + timedelta(days=i) for i in range(max(0, (end - start).days + 1))]
        present_days = sum(1 for d in present if start <= d <= end)
        # A Sunday is a day off, not a day to be counted against them - unless they came in anyway.
        days = sum(1 for d in in_range if (d.weekday() != 6 or d in present or works_sundays(worker)) and (d not in off or d in present))
    # Someone who arrived from Users & roles (see app/auth.py sync_worker_for_user) starts with none of
    # their own HR detail filled in - flagged here so the admin can find and fill them in from Edit, until
    # they do (any phone or joining date on file clears it, not a separate "done" switch to maintain).
    needs_details = worker.source == "user_account" and not worker.phone and not worker.joining_date
    return {"id": worker.id, "name": worker.name, "role_key": worker.role_key or UNASSIGNED, "deployed": deployed,
            "week": week, "present_days": present_days, "days": days, "needs_details": needs_details}


@workforce_bp.get("")
def workforce():
    period, data_until = _period()
    today = date.today()
    workers = Worker.query.order_by(Worker.name).all()
    roles = {r.key: r.name for r in Role.query.filter(Role.key != "admin").order_by(Role.name)}
    book = HolidayBook(min([today - timedelta(days=WEEK_DAYS)] + ([period[0]] if period else [])), today)
    groups = {}
    for w in workers:
        key = w.role_key if w.role_key in roles else UNASSIGNED
        groups.setdefault(key, []).append(_person_row(w, period, data_until, today, book))
    return jsonify(
        **groups, roles=roles,          # roles is a {key: name} object, not an array, so it's not mistaken
        today=today.isoformat(), data_until=data_until.isoformat() if data_until else None,  # for a group above
        period={"start": period[0].isoformat(), "end": period[1].isoformat()} if period else None,
    )


@workforce_bp.get("/<int:worker_id>")
def person(worker_id):
    worker = db.session.get(Worker, worker_id)
    if worker is None:
        abort(404)
    _, data_until = _period()
    today = date.today()
    # From the day they joined (kohal, 2026-11-08: "attendance should start from date of joining") up to today - not only the last
    # 30 days with data. Without a joining date on file, from the first day they have any attendance at all.
    start = _record_start(worker)
    own = None
    records = []
    holidays = []
    if start is not None:
        start = max(start, today - timedelta(days=RECORD_MAX_DAYS - 1))
        if start <= today:
            own = {"start": start.isoformat(), "end": today.isoformat()}
            records = _attendance_records(worker, start, today)
            holidays = [{"date": d.isoformat(), "name": n}
                        for d, n in sorted(HolidayBook(start, today).labels(worker).items())]
    roles = {r.key: r.name for r in Role.query.filter(Role.key != "admin").order_by(Role.name)}
    from .attendance import can_manage_attendance
    return jsonify(worker=worker.to_dict(detail=True), period=own, attendance=records, holidays=holidays, roles=roles,
                   can_edit_attendance=can_manage_attendance(g.user),
                   payment_modes=PAYMENT_MODES, currency=settings_for_client()["currency"],
                   today=date.today().isoformat(), data_until=data_until.isoformat() if data_until else None)


def _record_start(worker):
    """Where one person's attendance record starts: their joining date, else the first day any attendance was recorded for them
    (the WhatsApp import, a day added by hand, or their own approved check-in), else None."""
    if worker.joining_date:
        return worker.joining_date
    firsts = [worker.first_seen,
              db.session.query(func.min(WorkerAttendance.work_date)).filter(WorkerAttendance.worker_id == worker.id).scalar()]
    if worker.user_code:
        firsts.append(db.session.query(func.min(Attendance.work_date))
                      .filter(Attendance.user_code == worker.user_code, Attendance.status == "approved").scalar())
    firsts = [d for d in firsts if d is not None]
    return min(firsts) if firsts else None


def _payload():
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    return payload


def _employee_fields(payload):
    """name, role_key and the full HR detail set - only the keys actually present in the request are
    checked or returned (same partial-update rule as Fields itself), so a PATCH that only sends
    {"payments": [...]} doesn't also have to resend the name, and doesn't blank it out either."""
    f = Fields(payload)
    f.text("name", 120, required=True, label="a name")
    f.integer("age", 14, 90)
    f.text("qualification", 160)
    f.text("experience", 200)
    f.text("skills", 400)
    f.text("phone", 40)
    f.text("upi_id", 80)
    f.date("joining_date")
    f.text("pf_number", 60)
    f.text("esic_number", 60)
    f.text("reference", 200)
    data, errors = f.data, f.errors
    # A UPI ID looks like name@bank (kohal, 2026-11-02) - optional, but if given it has to be one, since a payment
    # app is opened with it.
    if data.get("upi_id") and not UPI_ID.match(data["upi_id"]):
        errors["upi_id"] = "Enter a UPI ID like name@bank"

    if "role_key" in payload:
        raw_role = payload["role_key"]
        if raw_role in (None, "", UNASSIGNED):
            data["role_key"] = None
        elif db.session.get(Role, raw_role) is None or raw_role == "admin":
            errors["role_key"] = "Choose a role from the list"
        else:
            data["role_key"] = raw_role

    # Salary, daily wages, or contractor (kohal, 2026-10-17: "make salary or daily wages as binary and
    # dropdown... single selection"; kohal, 2026-10-17 later the same day: "add contractor as well") - a
    # plain "not set" is no longer offered once the field is touched at all; an existing worker saved before
    # this change can still sit with "" until their own record is next edited. The amount that goes with it
    # is a whole-rupee figure, not money with paise - per month for a salary, per day for daily wages, or
    # the contract amount for a contractor - and is required together with the type, since showing the box
    # at all (see people.js) means it needs a number in it.
    if "employment_type" in payload:
        raw = payload["employment_type"]
        if raw in EMPLOYMENT_TYPES:
            data["employment_type"] = raw
        else:
            errors["employment_type"] = "Choose salary, daily wages, or contractor"

    if "wage_amount" in payload:
        raw = payload["wage_amount"]
        if raw in (None, ""):
            errors.setdefault("wage_amount", "Enter the amount")
        else:
            try:
                amount = int(str(raw))
            except (TypeError, ValueError):
                errors["wage_amount"] = "Enter a whole number"
            else:
                if amount <= 0 or amount > 10_000_000:
                    errors["wage_amount"] = "Enter a number from 1 to 1,00,00,000"
                else:
                    data["wage_amount"] = amount

    # House rent / petrol (kohal, 2026-11-08): a fixed monthly amount added to a salary on the payment sheet. Blank means none.
    if "allowance_amount" in payload:
        raw = payload["allowance_amount"]
        if raw in (None, ""):
            data["allowance_amount"] = None
        else:
            try:
                amount = int(str(raw))
            except (TypeError, ValueError):
                errors["allowance_amount"] = "Enter a whole number"
            else:
                if amount < 0 or amount > 10_000_000:
                    errors["allowance_amount"] = "Enter a number from 0 to 1,00,00,000"
                else:
                    data["allowance_amount"] = amount or None

    # Fooding opt-in (kohal, 2026-10-18: "now there are salaried employees which can be on 200rs fooding
    # thing... a check mark... named 'fooding?'") - a daily-wage employee is already eligible regardless of
    # this (see Worker.fooding_eligible); this is purely the switch for anyone else.
    if "fooding_opt_in" in payload:
        data["fooding_opt_in"] = bool(payload["fooding_opt_in"])
    # Petrol payment (kohal, 2026-10-27) - on means odometer photo + reading at every check-in and check-out.
    if "petrol_enabled" in payload:
        data["petrol_enabled"] = bool(payload["petrol_enabled"])

    return data, errors


def _payments(raw, errors):
    """Check a salary/wages log from the request - same shape and the same check as a project's payment
    schedule (see projects.py's _payments). Returns a list of dicts, or None if it has problems."""
    if not isinstance(raw, list) or len(raw) > 60:
        errors["payments"] = "The payment log should be a list of up to 60 entries"
        return None
    rows = []
    for i, item in enumerate(raw, start=1):
        f = Fields(item if isinstance(item, dict) else {})
        f.text("label", 120, required=True, label="a name for each payment entry")
        f.date("due_date")
        f.date("paid_date")
        f.date("period_start")
        f.text("comments", 2000)
        if isinstance(item, dict) and item.get("mode") not in (None, "", *ACCEPTED_PAYMENT_MODES):
            f.errors["mode"] = "Choose one of the accounts"
        # A pay period always starts on the 1st or the 16th (see app/payroll.py) - anything else can't be
        # matched back to a real slot, so it's rejected rather than silently kept as an orphan date.
        if f.data.get("period_start") is not None and f.data["period_start"].day not in (1, 16):
            f.errors["period_start"] = "Pick a pay period, not just any date"
        problems = dict(f.errors)
        amount = parse_money(item.get("amount", 0) if isinstance(item, dict) else 0, problems, "amount")
        if problems:
            errors["payments"] = f"Payment entry {i}: {next(iter(problems.values()))}"
            return None
        rows.append({
            "label": f.data["label"], "amount": amount, "due_date": f.data.get("due_date"),
            "mode": (item.get("mode") or "") if isinstance(item, dict) else "",
            "paid_date": f.data.get("paid_date"), "comments": f.data.get("comments", ""),
            "period_start": f.data.get("period_start"),
        })
    return rows


def _role_change_for_login(worker, data, errors):
    """The role here and the person's login role (Users & roles) are one and the same (kohal, 2026-11-08: "role in employee
    management form and user and roles form should be connected ... and vice versa") - Users & roles already copies its role onto
    the employee (auth.sync_worker_for_user); this is the other way. Returns the User whose role should change with this edit, or
    None. The same rules Users & roles keeps: a login always has a role, and client / sub-admin are given from their own screens."""
    if "role_key" not in data or not worker.user_code:
        return None
    user = db.session.get(User, worker.user_code)
    new = data["role_key"]
    if user is None or user.is_admin or new == user.role_key:
        return None
    if new is None:
        errors["role_key"] = "This person signs in to the app, so they need a role - pick one"
    elif new == "client":
        errors["role_key"] = "A client gets access from their own page, under Clients"
    elif new == "sub_admin":
        errors["role_key"] = "Make someone a sub-admin from Users & roles, where their states are picked too"
    elif user.role_key == "client":
        errors["role_key"] = "This login belongs to a client - change it from Users & roles"
    return user


def _fooding_opening(worker, payload, will_have_fooding, errors):
    """(amount, day) when the request carries a fooding starting balance and date that differ from what is saved, else None
    (kohal, 2026-11-13: "in employment management form, fooding starting date and starting balance ... similar to account
    starting date and balance"). Both are needed together, the day cannot be in the future, and fooding has to be on."""
    raw_day, raw_amount = payload.get("fooding_start_date"), payload.get("fooding_start_balance")
    if raw_day in (None, "") and raw_amount in (None, ""):
        return None
    f = Fields({"fooding_start_date": raw_day})
    f.date("fooding_start_date")
    day = f.data.get("fooding_start_date")
    amount = parse_money(raw_amount, errors, "fooding_start_balance") if raw_amount not in (None, "") else None
    if f.errors:
        errors.update(f.errors)
    elif day is None:
        errors["fooding_start_date"] = "Pick the day this balance was true"
    elif day > today_local():
        errors["fooding_start_date"] = "That day hasn't happened yet"
    if amount is None and "fooding_start_balance" not in errors:
        errors["fooding_start_balance"] = "Enter the starting balance (0 if there was none)"
    if not will_have_fooding and not errors:
        errors["fooding_start_date"] = "Switch Fooding on to give it a starting balance"
    if errors.get("fooding_start_date") or errors.get("fooding_start_balance"):
        return None
    account = worker.fooding_account
    if account is not None and (account.opening_amount, account.opening_date) == (amount, day):
        return None                                  # unchanged - saving the rest of the form must not recalculate anything
    return amount, day


@workforce_bp.patch("/<int:worker_id>")
def edit_worker(worker_id):
    """Change a person's details, role, or their whole salary/wages log (sent as one list, same as a
    project's payment schedule - see persistSteps in people.js)."""
    worker = db.session.get(Worker, worker_id)
    if worker is None:
        abort(404)
    payload = _payload()
    data, errors = _employee_fields(payload)
    payments = None
    if "payments" in payload:
        payments = _payments(payload["payments"], errors)
    login = _role_change_for_login(worker, data, errors)
    opening = _fooding_opening(worker, payload, data.get("fooding_opt_in", worker.fooding_opt_in), errors)
    if payments is not None and not errors:
        # Salary / wages paid out can't take an account below zero (kohal, 2026-12-11) - only what this save newly pays counts.
        for account, (added, removed, latest) in schedule_changes(list(worker.payments), payments).items():
            if added > 0 and (short := spend_error(account, added, latest, freed=removed)):
                errors["payments"] = short
                break
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    for field, value in data.items():
        setattr(worker, field, value)
    if opening is not None:
        from .fooding import set_opening                    # imported here: fooding.py imports auth, which imports this module
        set_opening(worker, *opening)
    if login is not None:
        login.role_key = data["role_key"]
    if payments is not None:
        worker.payments = keep_recorded_at(list(worker.payments), [
            WorkerPayment(label=p["label"], amount=p["amount"], due_date=p["due_date"], mode=p["mode"],
                          paid_date=p["paid_date"], comments=p["comments"], period_start=p["period_start"], position=i)
            for i, p in enumerate(payments, start=1)
        ])
    db.session.commit()
    return jsonify(worker=worker.to_dict(detail=True))


@workforce_bp.delete("/<int:worker_id>")
def delete_worker(worker_id):
    """Removes the person and their attendance history. Leads/surveys they were ever picked as the
    enquired-by or surveyor on keep existing, just without that attribution (see models.py)."""
    worker = db.session.get(Worker, worker_id)
    if worker is None:
        abort(404)
    db.session.delete(worker)
    db.session.commit()
    return "", 204
