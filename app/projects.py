"""Projects (the Project Management service): work orders, amounts, terms and the payment schedule.
A project normally starts from a won lead (create_project_from_lead) and is then completed by the project
manager or the admin. Work that is already running can be added directly (create_project)."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, g, jsonify, render_template, request
from sqlalchemy import func
from werkzeug.exceptions import abort

from . import inventory as inv
from .adhoc import _adhoc_kind, requested_names, stage_info, stock_options
from .auth import PROJECT_MANAGER_ROLE_KEYS, can_add_project_expenses, can_manage_bills, visible_clients, visible_projects
from .constants import (
    ACCEPTED_PAYMENT_MODES, PAUSE_REASONS, PAYMENT_ACCOUNTS, PAYMENT_MODES, PROJECT_ATTACHMENT_TYPES, PROJECT_DOCUMENT_TYPES, PROJECT_EXPENSE_CATEGORIES,
    PROJECT_STAGES,
)
from .extensions import db
from .models import Activity, Attendance, CashPurchase, Client, CommissionPayment, FoodingAccount, Material, MaterialMovement, Project, ProjectDocument, ProjectExpense, ProjectPayment, ProjectStage, ProjectStagePhoto, Service, User, Worker, WorkerAttendance, keep_recorded_at, settings_for_client, utcnow
from . import project_cash
from .accounts import spend_error
from .modules import check_module
from .reference_data import PROJECT_STATUSES
from .constants import ADHOC_STATUSES
from .timeutil import to_local, today_local
from .uploads import DOCUMENT_TYPES, IMAGE_TYPES, UploadError, copy_upload, delete_upload, save_upload
from .validation import Fields, api_errors, parse_money

bp = Blueprint("projects", __name__)
api_errors(bp)

PINCODE_RE = re.compile(r"[1-9][0-9]{5}")
PROJECT_DOCUMENT_LABELS = dict(PROJECT_DOCUMENT_TYPES)
PROJECT_ATTACHMENT_LABELS = dict(PROJECT_ATTACHMENT_TYPES)
PROJECT_STAGE_KEYS = {key for key, _label, _note in PROJECT_STAGES}


def _join_and(items: list) -> str:
    if len(items) <= 1:
        return items[0] if items else ""
    return ", ".join(items[:-1]) + " and " + items[-1]


def _missing_documents_message(project) -> str:
    labels = [PROJECT_DOCUMENT_LABELS[k] for k in project.missing_documents]
    return f"Upload the {_join_and(labels)} before closing this project."


class ProjectError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.message, self.status = message, status


@bp.before_request
def _projects_service():
    check_module("projects")


def create_project_from_lead(lead, user):
    """Turn a won lead into a project. Winning is the moment the admin maps it to a client - either an
    existing one (lead.client_id, set on the same request that moved it to Won) or a brand-new one, never
    guessed by matching names, so two enquiries that happen to share a name never merge on their own.
    Returns (project, reused)."""
    if lead.stage != "Won":
        raise ProjectError("Only a won lead can become a project.")
    if lead.project is not None:
        raise ProjectError("This lead already has a project.", 409)

    owner = lead.owner_code or user.code
    name = lead.company or lead.contact_name
    survey = lead.survey  # set by now - Won requires the site survey step, which is where site details live

    if lead.client_id is not None:
        client = lead.client
        reused = True
    else:
        client = Client(
            name=name, contact_name=lead.contact_name if lead.company else "", phone=lead.phone, email=lead.email,
            site_category=survey.site_category if survey else "", pincode=survey.site_pincode if survey else "",
            state=survey.site_state if survey else "", district=survey.site_district if survey else "",
            city=survey.site_city if survey else "", address=survey.site_address if survey else "", owner_code=owner,
        )
        db.session.add(client)
        reused = False

    # The site name is what tells this project apart from another at the same client (a client can go on
    # to have more than one), so it leads the title whenever the survey captured one.
    service_names = [s.name for s in lead.services] if lead.services else ([lead.service] if lead.service else [])
    if survey and survey.site_name:
        title = survey.site_name
    elif service_names:
        title = f"{client.name} - {', '.join(service_names)}"
    else:
        title = client.name
    latest_round = max(lead.negotiations, key=lambda n: n.round_no, default=None)
    estimated_amount = (latest_round.estimate if latest_round and latest_round.estimate is not None else None) or lead.est_value

    project = Project(
        client=client, lead=lead, title=title,
        work_category=lead.service, services=list(lead.services), estimated_amount=estimated_amount, owner_code=owner,
        site_name=survey.site_name if survey else "",
        site_pincode=survey.site_pincode if survey else "", site_state=survey.site_state if survey else "",
        site_district=survey.site_district if survey else "", site_city=survey.site_city if survey else "",
        site_address=survey.site_address if survey else "",
        work_order_no=lead.work_order_no, work_order_date=lead.work_order_date,
    )
    # The advance that won the lead is the project's first payment step, already received - it carries
    # over so the project doesn't start its payment schedule from a blank page.
    if lead.advance_amount is not None:
        project.payments.append(ProjectPayment(
            label="Advance", amount=lead.advance_amount, due_date=lead.advance_date, position=1,
            mode=lead.advance_mode, paid_date=lead.advance_date, comments=lead.advance_comments, recorded_at=lead.advance_recorded_at,
        ))
    db.session.add(project)
    db.session.flush()
    # The work order (BOQ) and purchase order uploaded on the lead come along as the project's own copies.
    for doc in lead.documents:
        project.documents.append(ProjectDocument(
            doc_type=doc.doc_type, filename=copy_upload("lead_documents", doc.filename, "project_documents"),
            uploaded_by_code=doc.uploaded_by_code,
        ))
    lead.activities.insert(0, Activity(kind="project", text=f"Project {project.code} created"))
    return project, reused


def brought_by(lead, added_by=None):
    """Who brought the work in: the staff member who took the enquiry ("Enquired by" on the lead), else
    whoever entered the lead, else whoever added it by hand (added_by). None when nobody is recorded."""
    if lead is not None and lead.enquired_by is not None:
        return {"name": lead.enquired_by.name, "how": "Took the enquiry"}
    if lead is not None and lead.owner is not None:
        return {"name": lead.owner.name, "how": "Entered the lead"}
    if added_by is not None:
        return {"name": added_by.name, "how": "Added it"}
    return None


def _team(project):
    """Everyone whose attendance was recorded against this project - app users checking in to it, and
    manpower/staff whose WhatsApp attendance matched it - with how many days and their latest one, most
    days first."""
    people = {}

    def add(key, name, kind, day):
        row = people.setdefault(key, {"name": name, "kind": kind, "days": 0, "last_day": None})
        row["days"] += 1
        row["last_day"] = max(row["last_day"] or day, day)

    # Only an approved day counts (see Attendance.status) - a pending one isn't a verified day's work yet.
    for a in Attendance.query.filter_by(project_id=project.id, status="approved"):
        add(("user", a.user_code), a.user.name, "App user", a.work_date)
    for a in WorkerAttendance.query.filter_by(project_id=project.id, status="present"):
        add(("worker", a.worker_id), a.worker.name, a.worker.category.capitalize(), a.work_date)
    rows = sorted(people.values(), key=lambda r: (-r["days"], r["name"].lower()))
    return [{**r, "last_day": r["last_day"].isoformat()} for r in rows]


def _project_or_404(project_id: int) -> Project:
    project = visible_projects().filter(Project.id == project_id).first()
    if project is None:
        abort(404)
    return project


def _payments(raw, errors):
    """Check a payment schedule from the request. Returns a list of dicts, or None if it has problems."""
    if not isinstance(raw, list) or len(raw) > 30:
        errors["payments"] = "The payment schedule should be a list of up to 30 steps"
        return None
    rows = []
    for i, item in enumerate(raw, start=1):
        f = Fields(item if isinstance(item, dict) else {})
        f.text("label", 120, required=True, label="a name for each payment step")
        f.date("due_date")
        f.date("paid_date")
        f.text("comments", 2000)
        if isinstance(item, dict) and item.get("mode") not in (None, "", *ACCEPTED_PAYMENT_MODES):
            f.errors["mode"] = "Choose one of the accounts"
        problems = dict(f.errors)
        amount = parse_money(item.get("amount", 0) if isinstance(item, dict) else 0, problems, "amount")
        if problems:
            errors["payments"] = f"Payment step {i}: {next(iter(problems.values()))}"
            return None
        rows.append({
            "label": f.data["label"], "amount": amount, "due_date": f.data.get("due_date"),
            "mode": (item.get("mode") or "") if isinstance(item, dict) else "",
            "paid_date": f.data.get("paid_date"), "comments": f.data.get("comments", ""),
        })
    return rows


@bp.get("/projects")
def page():
    title = "Projects" if g.user.sees_all else "My projects"
    return render_template("projects.html", page_title=title)


def can_see_running_projects(user) -> bool:
    """Who gets the "Running today" subtab (kohal, 2026-11-06: "visible to PM, admin" and then "have it for accountant as well") -
    the admin, any project manager and the accountant."""
    return user.is_admin or user.role_key in PROJECT_MANAGER_ROLE_KEYS or user.role_key == "accounts"


@bp.get("/api/projects/running-today")
def running_today():
    """The projects running today (kohal, 2026-11-06: "running projects for any day means if there are attendance on that project ...
    each day it will vary due to attendance"): a project is running on a day when someone's attendance is recorded against it that
    day - an app check-in (approved, or still waiting for approval - the people are on site either way; rejected ones are not) or a
    present day recorded for an employee (the WhatsApp import, or added by the admin). Only the projects this person may see."""
    if not can_see_running_projects(g.user):
        abort(403, "Only the admin, a project manager or the accountant can see this.")
    today = today_local()
    visible = {p.id: p for p in visible_projects().all()}
    people = {}                                              # project id -> {person key -> {name, pending}}

    def add(project_id, key, name, pending=False):
        if project_id in visible:
            row = people.setdefault(project_id, {}).setdefault(key, {"name": name, "pending": pending})
            row["pending"] = row["pending"] and pending       # on site by one record or another: only pending when every record is

    for a in Attendance.query.filter(Attendance.work_date == today, Attendance.project_id.isnot(None), Attendance.status.in_(["approved", "pending"])):
        add(a.project_id, ("user", a.user_code), a.user.name, a.status == "pending")
    for a in WorkerAttendance.query.filter(WorkerAttendance.work_date == today, WorkerAttendance.project_id.isnot(None), WorkerAttendance.status == "present"):
        # An employee with a login of their own is the same person as that login's check-in - counted once.
        add(a.project_id, ("user", a.worker.user_code) if a.worker.user_code else ("worker", a.worker_id), a.worker.name)
    rows = []
    for pid, on_site in people.items():
        names = sorted(on_site.values(), key=lambda r: r["name"].lower())
        rows.append({**visible[pid].to_dict(), "on_site": [{"name": r["name"], "pending": r["pending"]} for r in names]})
    rows.sort(key=lambda r: (-len(r["on_site"]), r["title"].lower()))
    return jsonify(date=today.isoformat(), projects=rows, currency=settings_for_client()["currency"])


@bp.get("/api/projects/expense-approvals")
def expense_approvals():
    """The projects with an expense or commission part waiting on the admin (kohal, 2026-12-16: "show the projects which needs approval and
    count of approvals needed"), the longest-waiting first. Each is approved on the project's Expense tab, through the cash purchase routes
    (app/cash_purchases.py), since what waits is the person's cash entry."""
    if not g.user.is_admin:
        abort(403, "Only the admin approves expenses.")
    waiting = {}
    for entry in (CashPurchase.query.filter(CashPurchase.status == "pending", CashPurchase.project_id.isnot(None))
                  .order_by(CashPurchase.created_at, CashPurchase.id)):
        waiting.setdefault(entry.project_id, []).append(entry)
    rows = []
    for project_id, entries in waiting.items():
        project = db.session.get(Project, project_id)
        rows.append({**project.to_dict(), "waiting": len(entries), "waiting_total": float(sum(e.amount for e in entries))})
    return jsonify(projects=rows, currency=settings_for_client()["currency"])


@bp.get("/api/projects")
def list_projects():
    projects = visible_projects().order_by(Project.id.desc()).all()
    settings = settings_for_client()
    return jsonify(
        can_see_running=can_see_running_projects(g.user),
        can_approve_expenses=g.user.is_admin,
        projects=[p.to_dict() for p in projects],
        statuses=PROJECT_STATUSES,
        currency=settings["currency"],
        services=settings["services"],                      # for the Add project form
        payment_modes=PAYMENT_MODES,
        clients=[{"id": c.id, "name": c.name} for c in visible_clients().filter(Client.is_adhoc.is_(False)).order_by(Client.name)],
    )


@bp.post("/api/projects")
def create_project():
    """Add a project that did not come from a lead (for example one that is already running).
    Pick an existing client or give the name of a new one; the rest is filled in on the project screen."""
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")

    f = Fields(payload)
    f.text("title", 160)
    f.text("site_name", 160)
    f.text("new_client_name", 160)
    f.text("new_contact_name", 120)
    f.text("new_phone", 40)
    f.choice("status", PROJECT_STATUSES)
    f.money("estimated_amount")
    f.text("work_order_no", 60)
    f.date("work_order_date")
    f.money("advance_amount")
    f.date("advance_date")
    f.text("advance_comments", 2000)
    errors = dict(f.errors)

    client = None
    raw_id = payload.get("client_id")
    if raw_id not in (None, ""):
        try:
            client = visible_clients().filter(Client.id == int(raw_id)).first()
        except (TypeError, ValueError):
            client = None
        if client is None:
            errors["client_id"] = "Choose a client from the list"
    else:
        name = f.data.get("new_client_name", "")
        if not name:
            errors["client_id"] = "Choose a client, or enter the name of a new one"
        else:
            client = Client.query.filter(func.lower(Client.name) == name.lower()).first() or Client(
                name=name, owner_code=g.user.code,
                contact_name=f.data.get("new_contact_name", ""), phone=f.data.get("new_phone", ""))

    raw_services = payload.get("services")
    names = [s for s in dict.fromkeys(raw_services or []) if isinstance(s, str)] if isinstance(raw_services, list) else []
    services = Service.query.filter(Service.name.in_(names)).all() if names else []
    if len(services) != len(names):
        errors["services"] = "Choose valid services"

    estimated = f.data.get("estimated_amount")
    advance = f.data.get("advance_amount")
    advance_mode = payload.get("advance_mode") or None
    if advance is not None:
        if not f.data.get("advance_date"):
            errors["advance_date"] = "This field is required"
        if advance_mode not in PAYMENT_MODES:
            errors["advance_mode"] = "Choose how the advance was paid"
        if estimated is not None and advance > estimated:
            errors["advance_amount"] = "The advance cannot be more than the estimated amount"

    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422

    service_names = [s.name for s in services]
    site_name = f.data.get("site_name", "")
    title = site_name or f.data.get("title") or (f"{client.name} - {', '.join(service_names)}" if service_names else client.name)
    project = Project(
        client=client, title=title[:160], site_name=site_name, work_category=", ".join(service_names), services=services,
        status=f.data.get("status", "running"), estimated_amount=estimated,
        work_order_no=f.data.get("work_order_no", ""), work_order_date=f.data.get("work_order_date"),
        owner_code=g.user.code,
        manager_code=g.user.code if g.user.role_key in PROJECT_MANAGER_ROLE_KEYS else None,   # a manager who adds it runs it
    )
    if advance is not None:
        project.payments.append(ProjectPayment(
            label="Advance", amount=advance, due_date=f.data["advance_date"], paid_date=f.data["advance_date"],
            position=1, mode=advance_mode, comments=f.data.get("advance_comments", ""), recorded_at=utcnow(),
        ))
    db.session.add(project)
    db.session.commit()
    return jsonify(_detail(project)), 201


def _material_costs(project):
    """What's been issued to this project, net of anything sent back (Inventory's own stock ledger - see
    app/inventory.py), for the Materials tab: one row per approved issue or return, at whatever rate the
    stock actually cost at the time, same figures Inventory itself shows. A return's own amount comes back
    negative, so the total nets out on its own (kohal, 2026-10-20: "some of them are not used in the
    project, so there should be a return to inventory request as well" - the project's own cost should
    drop back down once material it never used is sent back). Not gated on the Inventory module - this is
    the project's own expense, not a stock-management action. A still-pending or rejected request never
    moved stock either way (see MaterialMovement.status), so it isn't a real cost yet and stays off this
    list - see material_requests for those."""
    movements = (
        MaterialMovement.query.filter_by(project_id=project.id, status="approved")
        .filter(MaterialMovement.kind.in_(("out", "in")))
        .order_by(MaterialMovement.entry_date.desc(), MaterialMovement.id.desc())
        .all()
    )
    rows = [{
        "id": mv.id, "material_id": mv.material_id, "material_name": mv.material.name,
        "material_code": mv.material.code, "unit": mv.material.unit, "kind": mv.kind,
        "quantity": float(mv.quantity), "rate": float(mv.rate),
        "amount": float(mv.amount) if mv.kind == "out" else -float(mv.amount),
        "entry_date": mv.entry_date.isoformat(), "note": mv.note,
        "given_by_name": mv.given_by.name if mv.given_by else None,
    } for mv in movements]
    total = sum((Decimal(str(r["amount"])) for r in rows), start=Decimal("0"))
    return rows, float(total)


def _expenses(project):
    """Money paid out of this project, not to the client - commission for now (kohal, 2026-10-18), with
    food meant to join it later as more ProjectExpense.kind values (daily wages are computed instead, see
    _wage_expenses below, rather than entered here). One row per entry, same shape as _material_costs above."""
    rows = [e.to_dict() for e in project.expenses]
    total = float(sum((e.amount for e in project.expenses), start=Decimal("0")))
    return rows, total


def _first_project_days(workers):
    """{(project id, worker id): {days}} - which days each of these workers counts for which project. A day is paid and fed once, so
    someone at two projects on one day counts only for the one checked into first (kohal, 2026-12-16: "it should go only towards the first
    project attendance", for wages and fooding alike). Attendance is their own app check-in (Attendance, approved) or a WhatsApp day logged
    for them (WorkerAttendance, present) - the same two sources _team above combines."""
    by_user = {w.user_code: w.id for w in workers if w.user_code}
    seen = []                                           # (worker id, day, check-in in local time or None, project id)
    if workers:
        seen += [(a.worker_id, a.work_date, a.check_in_at, a.project_id) for a in WorkerAttendance.query.filter(
            WorkerAttendance.worker_id.in_([w.id for w in workers]), WorkerAttendance.status == "present",
            WorkerAttendance.project_id.isnot(None))]
    if by_user:
        seen += [(by_user[a.user_code], a.work_date, to_local(a.check_in_at).replace(tzinfo=None), a.project_id) for a in Attendance.query.filter(
            Attendance.user_code.in_(by_user), Attendance.status == "approved", Attendance.project_id.isnot(None))]
    first = {}                                          # (worker id, day) -> (no time, time, project id): the smallest is the first
    for worker_id, day, at, project_id in seen:
        rank = (at is None, at or datetime.min, project_id)
        if (worker_id, day) not in first or rank < first[(worker_id, day)]:
            first[(worker_id, day)] = rank
    out = {}
    for (worker_id, day), (_, _, project_id) in first.items():
        out.setdefault((project_id, worker_id), set()).add(day)
    return out


def _wage_days():
    """The days each project pays a wage for (see _first_project_days) - daily-wage workers with a wage set."""
    return _first_project_days(Worker.query.filter_by(employment_type="daily_wages").filter(Worker.wage_amount.isnot(None)).all())


def _wage_expenses(project, days=None):
    """A daily-wage worker's cost on this project, computed rather than entered (kohal, 2026-10-20: "for
    every daily wages worker, admin has entered the daily wage amount... if the worker checks in project 1
    on day 1,2,3, then the total expense will be = (daily wages*3)") - their day rate times how many days this
    project pays for (see _first_project_days). Only employment_type == 'daily_wages' workers with a wage_amount
    set are counted; a salaried worker's attendance isn't project-costed this way."""
    days = _wage_days() if days is None else days
    rows = []
    for (project_id, worker_id), dates in days.items():
        if project_id != project.id:
            continue
        w = db.session.get(Worker, worker_id)
        amount = (w.wage_amount * len(dates)).quantize(Decimal("0.01"))
        rows.append({
            "worker_id": w.id, "worker_name": w.name, "days": len(dates),
            "wage_amount": float(w.wage_amount), "amount": float(amount),
        })
    rows.sort(key=lambda r: r["worker_name"].lower())
    total = float(sum((Decimal(str(r["amount"])) for r in rows), start=Decimal("0")))
    return rows, total


def _fooding_days():
    """The days whose food each project carries (kohal, 2026-12-16: "cal total fooding expenses towards a project based on attendance") -
    daily-wage workers with fooding on, one project a day (see _first_project_days)."""
    return _first_project_days(Worker.query.filter_by(employment_type="daily_wages", fooding_opt_in=True).all())


def _fooding_expenses(project, days=None):
    """This project's food, one row a worker: the daily amount for each day of theirs it carries (see _fooding_days). Worked out, never
    entered - the money itself leaves the accounts when it is credited to the employee's fooding balance."""
    days = _fooding_days() if days is None else days
    daily = FoodingAccount.DAILY_AMOUNT
    rows = []
    for (project_id, worker_id), dates in days.items():
        if project_id != project.id:
            continue
        rows.append({"worker_id": worker_id, "worker_name": db.session.get(Worker, worker_id).name, "days": len(dates),
                     "daily_amount": float(daily), "amount": float(daily * len(dates))})
    rows.sort(key=lambda r: r["worker_name"].lower())
    return rows, float(sum((Decimal(str(r["amount"])) for r in rows), start=Decimal("0")))


def _detail(project):
    client = project.client
    can_assign = g.user.sees_all
    materials, total_material_cost = _material_costs(project)
    expenses, total_expense = _expenses(project)
    wage_expenses, total_wage_expense = _wage_expenses(project)
    fooding_expenses, total_fooding_expense = _fooding_expenses(project)
    # What is waiting on the admin's approval, and - for everyone else - the cash they would pay from (app/project_cash.py).
    waiting = project_cash.waiting(project.id)
    for row in expenses:
        row["waiting"] = float(sum((p.amount for p in waiting if p.commission_id == row["id"]), start=Decimal("0")))
    own_cash = None if g.user.is_admin else project_cash.cash_account_of(g.user)
    body = {
        "project": project.to_dict(detail=True),
        "client": {"id": client.id, "name": client.name, "contact_name": client.contact_name, "phone": client.phone, "gst_no": client.gst_no},
        "statuses": PROJECT_STATUSES,
        "currency": settings_for_client()["currency"],
        "payment_modes": PAYMENT_MODES,
        "document_types": PROJECT_DOCUMENT_TYPES,
        "attachment_types": PROJECT_ATTACHMENT_TYPES,
        # An adhoc project (app/adhoc.py) says which of its two services it is, so the items form shows the
        # right boxes (refilling has the three dates); empty for every normal project.
        "adhoc_kind": _adhoc_kind(project) if client.is_adhoc else "",
        "adhoc": stage_info(project) if client.is_adhoc else None,
        "adhoc_stock": stock_options() if client.is_adhoc else [],
        "adhoc_locked": sorted(requested_names(project)) if client.is_adhoc else [],
        "adhoc_charges": {"installation": float(project.installation_charge or 0), "transport": float(project.transport_charge or 0)},
        "can_assign_manager": can_assign,
        "materials": materials,
        "total_material_cost": total_material_cost,
        "expenses": expenses,
        "total_expense": total_expense,
        # Everything the project has cost (kohal, 2026-12-16: "show total expense cost which will be sum of all expenses") - the same sum as
        # the Projects report's cost to date. What is still waiting for approval is not in it.
        "total_cost": round(total_material_cost + total_wage_expense + total_fooding_expense + total_expense, 2),
        "total_commission": float(sum((e.amount for e in project.expenses if e.kind == "commission"), start=Decimal("0"))),
        "total_tally_expense": float(sum((e.amount for e in project.expenses if e.kind == "expense"), start=Decimal("0"))),
        "wage_expenses": wage_expenses,
        "total_wage_expense": total_wage_expense,
        "fooding_expenses": fooding_expenses,
        "total_fooding_expense": total_fooding_expense,
        "expense_categories": PROJECT_EXPENSE_CATEGORIES,
        "can_add_expenses": can_add_project_expenses(g.user),
        "is_admin": g.user.is_admin,          # only the admin names a bank account, and changes or removes what was paid
        "my_cash": float(own_cash.remaining) if own_cash else None,
        "waiting_expenses": [p.to_dict() for p in waiting],
        "stages": project.stage_rows,
        "current_stage_key": project.current_stage_key,
        "pause_reasons": PAUSE_REASONS,
        # For the commission form's worker picker - the Project manager Chandrapur role (kohal, 2026-10-18) and, since 2026-11-08,
        # any salaried employee ("i want to have any salaried employee to be selectable here").
        "commission_workers": [{"id": w.id, "name": w.name} for w in _commission_workers()],     # suggestions only, since 2026-11-09
        "payment_accounts": PAYMENT_ACCOUNTS,                  # a commission part is paid from one of these (kohal, 2026-11-08)
        "dashboard": {
            # "Running for" counts from the start date when one is set, else from when the project was added.
            "started": (project.start_date or to_local(project.created_at).date()).isoformat(),   # local day, not UTC
            "start_date_set": project.start_date is not None,
            "completed_at": project.completed_at.isoformat() + "Z" if project.completed_at else None,
            "brought_by": brought_by(project.lead, project.owner),
            "team": _team(project),
            "can_close": g.user.is_admin,
            "can_delete": g.user.is_admin,          # TEMPORARY - for the backfill, see delete_project
            # The Progress tab is admin-only on this side (kohal, 2026-10-22: "visible only to admin and
            # client role") - a client's own read-only view of it lives entirely separately, in
            # app/client_portal.py, not through this page at all (a client never reaches /api/projects).
            "can_see_progress": g.user.is_admin,
            "can_see_bills": can_manage_bills(g.user),         # the Bills part of the Bills & payment tab (app/billing.py)
        },
    }
    if can_assign:
        managers = User.query.filter(User.role_key.in_(PROJECT_MANAGER_ROLE_KEYS), User.is_active.is_(True)).order_by(User.name).all()
        body["managers"] = [{"code": u.code, "name": u.name} for u in managers]
    return body


@bp.get("/api/projects/<int:project_id>")
def get_project(project_id):
    return jsonify(_detail(_project_or_404(project_id)))


@bp.patch("/api/projects/<int:project_id>")
def update_project(project_id):
    project = _project_or_404(project_id)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")

    f = Fields(payload)
    f.text("title", 160, required=True, label="a project title")
    f.text("site_name", 160, required=True, label="the site name")
    f.choice("status", PROJECT_STATUSES + (ADHOC_STATUSES if project.client.is_adhoc else []))
    f.text("work_category", 120)
    f.text("work_order_no", 60)
    f.date("work_order_date")
    f.date("start_date")
    f.integer("completion_days", 0, 3650)
    f.money("estimated_amount")
    f.money("discount_amount", nullable=False)
    f.money("final_amount")
    f.text("payment_terms", 5000)
    f.text("special_terms", 5000)
    f.text("site_state", 80)
    f.text("site_district", 80)
    f.text("site_city", 120)
    f.text("site_address", 400)
    f.text("site_pincode", 6)
    errors, data = f.errors, f.data

    if data.get("site_pincode") and not PINCODE_RE.fullmatch(data["site_pincode"]):
        errors["site_pincode"] = "Enter a 6-digit pincode"

    if "manager_code" in payload:
        code = payload["manager_code"] or None
        if code != project.manager_code:
            if not g.user.sees_all:
                abort(403, "Only the admin can assign the project manager.")
            manager = db.session.get(User, code) if code else None
            if code and not (manager and manager.is_active and manager.role_key in PROJECT_MANAGER_ROLE_KEYS):
                errors["manager_code"] = "Choose a project manager from the list"
            else:
                data["manager_code"] = code

    # A project another team runs (kohal, 2026-11-14) - the admin's switch. An adhoc order is built on requesting material, so it cannot be one.
    if "managed_by_others" in payload:
        raw = payload["managed_by_others"]
        if not isinstance(raw, bool):
            errors["managed_by_others"] = "Choose on or off"
        elif raw != project.managed_by_others:
            if not g.user.is_admin:
                abort(403, "Only the admin can change this.")
            if raw and project.client.is_adhoc:
                errors["managed_by_others"] = "An adhoc order is built on requesting material, so it can't be switched to expenses only"
            else:
                data["managed_by_others"] = raw

    payments = None
    if "payments" in payload:
        payments = _payments(payload["payments"], errors)

    estimated = data["estimated_amount"] if "estimated_amount" in data else project.estimated_amount
    discount = data["discount_amount"] if "discount_amount" in data else (project.discount_amount or Decimal(0))
    final = data["final_amount"] if "final_amount" in data else project.final_amount
    if "estimated_amount" not in errors and "discount_amount" not in errors and estimated is not None:
        if discount > estimated:
            errors["discount_amount"] = "The discount cannot be more than the estimated amount"

    # Once a final measurement is in, it's the ceiling the schedule is checked against - not the
    # pre-measurement negotiated figure, which the final amount can come in above or below.
    net_ceiling = final if final is not None else (estimated - discount if estimated is not None else None)
    if "final_amount" not in errors and net_ceiling is not None and payments is not None and "payments" not in errors:
        if sum((p["amount"] for p in payments), Decimal(0)) > net_ceiling:
            errors["payments"] = "The payment steps add up to more than the net amount"

    # Same gate as the dedicated close route (see close_project) - status is just another field here, but
    # completing a project still needs the final measurement on file and fully paid either way.
    if data.get("status") == "completed" and project.status != "completed" and "status" not in errors:
        if final is None:
            errors["status"] = "Enter the final measurement amount before closing."
        elif project.missing_documents:
            errors["status"] = _missing_documents_message(project)
        elif project.paid_amount < final:
            errors["status"] = "The final amount hasn't been fully paid yet."

    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422

    # Recording the final measurement for the first time is itself a status move, same idea as entering
    # the work order moves a lead to its own next stage - unless this same request already said otherwise.
    newly_measured = "final_amount" in data and data["final_amount"] is not None and project.final_amount is None
    if newly_measured and "status" not in data and project.status != "completed":
        data["status"] = "final_estimate_sent"

    # The site name is the project's title - whichever one is sent, both are set to it.
    if "site_name" in data:
        data["title"] = data["site_name"]
    elif "title" in data:
        data["site_name"] = data["title"]
    for key, value in data.items():
        setattr(project, key, value)
    if project.status == "completed" and project.completed_at is None:
        project.completed_at = utcnow()
    elif project.status not in ("completed", "billed"):
        project.completed_at = None
    if payments is not None:
        project.payments = keep_recorded_at(list(project.payments), [
            ProjectPayment(
                label=p["label"], amount=p["amount"], due_date=p["due_date"], position=i,
                mode=p["mode"], paid_date=p["paid_date"], comments=p["comments"],
            )
            for i, p in enumerate(payments, start=1)
        ])
    db.session.commit()
    return jsonify(_detail(project))


@bp.post("/api/projects/<int:project_id>/close")
def close_project(project_id):
    """Close a project (mark it completed). Admin only - the project's own screen shows the button to the
    admin alone, and this refuses everyone else too. Needs the final measurement's amount on file (set via
    PATCH final_amount) and that amount fully paid - the sheet that collects both keeps this from firing
    before either is true, but the gate lives here too since that's just the UI's say-so."""
    if not g.user.is_admin:
        abort(403, "Only the admin can close a project.")
    project = _project_or_404(project_id)
    if project.status == "completed":
        return jsonify(error="This project is already closed."), 409
    if project.final_amount is None:
        abort(422, "Enter the final measurement amount before closing.")
    if project.missing_documents:
        abort(422, _missing_documents_message(project))
    if project.paid_amount < project.final_amount:
        abort(422, "The final amount hasn't been fully paid yet.")
    project.status = "completed"
    project.completed_at = utcnow()
    db.session.commit()
    return jsonify(_detail(project))


@bp.post("/api/projects/<int:project_id>/documents/<doc_type>")
def upload_document(project_id, doc_type):
    """One of the documents required before close_project will allow this project to close (kohal,
    2026-10-21: "need to mandatorily upload these 3 things once measure done = true. final estimate, work
    completion certi, final invoice mandatory upload") - admin only, same gate as closing itself since
    that's the only thing this serves. Re-uploading a type replaces what was there.

    The work order (BOQ) and purchase order go through the same route (kohal, 2026-10-26) but aren't closing
    documents, so anyone who can work on the project may add them, not just the admin."""
    if doc_type not in PROJECT_DOCUMENT_LABELS and doc_type not in PROJECT_ATTACHMENT_LABELS:
        abort(404)
    if doc_type in PROJECT_DOCUMENT_LABELS and not g.user.is_admin:
        abort(403, "Only the admin can upload a project's closing documents.")
    project = _project_or_404(project_id)
    files = request.files.getlist("file")
    if not files:
        abort(422, "Choose a file")
    try:
        filename = save_upload(files[0], "project_documents", allowed=DOCUMENT_TYPES)
    except UploadError as err:
        abort(422, err.message)
    existing = next((d for d in project.documents if d.doc_type == doc_type), None)
    if existing:
        delete_upload("project_documents", existing.filename)
        existing.filename = filename
        existing.uploaded_by_code = g.user.code
        existing.created_at = utcnow()
    else:
        db.session.add(ProjectDocument(
            project_id=project.id, doc_type=doc_type, filename=filename, uploaded_by_code=g.user.code,
        ))
    db.session.commit()
    return jsonify(_detail(project)), 201


@bp.delete("/api/projects/<int:project_id>/documents/<doc_type>")
def delete_document(project_id, doc_type):
    if doc_type not in PROJECT_DOCUMENT_LABELS and doc_type not in PROJECT_ATTACHMENT_LABELS:
        abort(404)
    if doc_type in PROJECT_DOCUMENT_LABELS and not g.user.is_admin:
        abort(403, "Only the admin can remove a project's closing documents.")
    project = _project_or_404(project_id)
    existing = next((d for d in project.documents if d.doc_type == doc_type), None)
    if existing:
        delete_upload("project_documents", existing.filename)
        db.session.delete(existing)
        db.session.commit()
    return jsonify(_detail(project))


# ---------- Progress tab: the fixed installation stage checklist (kohal, 2026-10-22) ----------
#
# One stage is ever workable at a time (Project.current_stage_key: the first not-done, in PROJECT_STAGES
# order) - the same one-stage-at-a-time model as a lead's own Lead.stage ("only when mark done of current
# stage then only goto next stage"). Every mutating action below checks against it: a not-yet-reached stage
# has nothing to edit, and a finished one is locked history unless reopened by un-marking it done first.

ONLY_CURRENT_STAGE_MSG = "Only the stage currently in progress can be changed."
PAUSE_REASON_KEYS = {key for key, _label in PAUSE_REASONS}


def _stage_or_404(project, stage_key):
    if stage_key not in PROJECT_STAGE_KEYS:
        abort(404)
    stage = next((s for s in project.stages if s.stage_key == stage_key), None)
    return stage


def _stage_or_create(project, stage_key):
    stage = _stage_or_404(project, stage_key)
    if stage is None:
        stage = ProjectStage(project_id=project.id, stage_key=stage_key)
        db.session.add(stage)
        project.stages.append(stage)
    return stage


def _is_last_done_stage(project, stage_key):
    """True if stage_key is done and no stage after it (in PROJECT_STAGES order) is also done - the one
    completed stage un-marking done is allowed to reopen, so "done" always stays an unbroken prefix."""
    order = [key for key, _label, _note in PROJECT_STAGES]
    by_key = {s.stage_key: s for s in project.stages}
    after = order[order.index(stage_key) + 1:]
    return not any(by_key.get(k) and by_key[k].done for k in after)


def _require_current_stage(project, stage_key):
    if stage_key != project.current_stage_key:
        abort(422, ONLY_CURRENT_STAGE_MSG)


@bp.patch("/api/projects/<int:project_id>/stages/<stage_key>")
def update_stage(project_id, stage_key):
    """Admin sets the planned day count and/or marks a stage done by hand (kohal, 2026-10-22: "admin will
    set the days and mark done") - not auto-advanced from the day count, which is just a target shown to
    the client. A row is created the first time either is touched (see _stage_or_create).

    Also sets up and clears the optional "pay before this stage can move on" gate (kohal, 2026-10-22: "give
    an option of adding 'add sheduled payment' checkbox after every step... only when that payment is
    marked as recived it should move to next step, until then it should show please pay for the project to
    move to next step")."""
    if not g.user.is_admin:
        abort(403, "Only the admin can update a project's progress.")
    project = _project_or_404(project_id)
    if stage_key not in PROJECT_STAGE_KEYS:
        abort(404)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")

    f = Fields(payload)
    f.integer("days", 0, 365)
    f.text("remarks", 2000)
    f.money("payment_amount")
    f.date("payment_due_date")
    if "done" in payload and not isinstance(payload["done"], bool):
        f.errors["done"] = "Say whether this stage is done or not"
    if "payment_required" in payload and not isinstance(payload["payment_required"], bool):
        f.errors["payment_required"] = "Say whether a payment is required"
    if "payment_received" in payload and not isinstance(payload["payment_received"], bool):
        f.errors["payment_received"] = "Say whether the payment was received"
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422

    stage = _stage_or_create(project, stage_key)
    if "days" in f.data and f.data["days"] != stage.days:
        _require_current_stage(project, stage_key)
        stage.days = f.data["days"]
    if "remarks" in f.data and f.data["remarks"] != stage.remarks:
        _require_current_stage(project, stage_key)
        stage.remarks = f.data["remarks"]
    if "payment_required" in payload and payload["payment_required"] != stage.payment_required:
        _require_current_stage(project, stage_key)
        stage.payment_required = payload["payment_required"]
        if not stage.payment_required:
            stage.payment_amount = None
            stage.payment_due_date = None
            stage.payment_received_at = None
    if "payment_amount" in f.data and f.data["payment_amount"] != stage.payment_amount:
        _require_current_stage(project, stage_key)
        stage.payment_amount = f.data["payment_amount"]
    if "payment_due_date" in f.data and f.data["payment_due_date"] != stage.payment_due_date:
        _require_current_stage(project, stage_key)
        stage.payment_due_date = f.data["payment_due_date"]
    if "payment_received" in payload:
        received = payload["payment_received"]
        if received != (stage.payment_received_at is not None):
            _require_current_stage(project, stage_key)
            stage.payment_received_at = utcnow() if received else None
    if "done" in payload:
        done = payload["done"]
        if done and not stage.done:
            _require_current_stage(project, stage_key)
            if stage.paused:
                abort(422, "Resume this stage before marking it done.")
            if stage.payment_required and stage.payment_received_at is None:
                abort(422, "Please pay for the project to move to the next step.")
            stage.done = True
            stage.completed_at = utcnow()
        elif not done and stage.done:
            if not _is_last_done_stage(project, stage_key):
                abort(422, "Only the most recently completed stage can be reopened.")
            stage.done = False
            stage.completed_at = None
    db.session.commit()
    return jsonify(_detail(project))


@bp.post("/api/projects/<int:project_id>/stages/<stage_key>/pause")
def pause_stage(project_id, stage_key):
    """Record why work on the current stage has stalled (kohal, 2026-10-22: "add pause button after each
    stage. if paused then whats the reason? payment not recieved, manpower shortage, material shortage") -
    current state only, not a log of every past pause (see ProjectStage.pause_reason). Admin only, and only
    on the stage actually in progress - nothing to pause on a stage that hasn't started or is already done."""
    if not g.user.is_admin:
        abort(403, "Only the admin can pause a project's progress.")
    project = _project_or_404(project_id)
    if stage_key not in PROJECT_STAGE_KEYS:
        abort(404)
    if stage_key != project.current_stage_key:
        abort(422, ONLY_CURRENT_STAGE_MSG)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")

    f = Fields(payload)
    f.choice("reason", PAUSE_REASON_KEYS)
    f.text("note", 500)
    if "reason" not in f.data:
        f.errors.setdefault("reason", "Choose a reason")
    if f.data.get("reason") == "other" and not f.data.get("note"):
        f.errors["note"] = "Say what the reason is"
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422

    stage = _stage_or_create(project, stage_key)
    stage.paused = True
    stage.pause_reason = f.data["reason"]
    stage.pause_note = f.data.get("note", "")
    stage.paused_at = utcnow()
    db.session.commit()
    return jsonify(_detail(project))


@bp.post("/api/projects/<int:project_id>/stages/<stage_key>/resume")
def resume_stage(project_id, stage_key):
    if not g.user.is_admin:
        abort(403, "Only the admin can resume a project's progress.")
    project = _project_or_404(project_id)
    stage = _stage_or_404(project, stage_key)
    if stage is None or not stage.paused:
        abort(422, "This stage isn't paused.")
    stage.paused = False
    stage.pause_reason = None
    stage.pause_note = ""
    stage.paused_at = None
    db.session.commit()
    return jsonify(_detail(project))


@bp.post("/api/projects/<int:project_id>/stages/<stage_key>/photos")
def upload_stage_photos(project_id, stage_key):
    if not g.user.is_admin:
        abort(403, "Only the admin can add a project's progress photos.")
    project = _project_or_404(project_id)
    if stage_key not in PROJECT_STAGE_KEYS:
        abort(404)
    if stage_key != project.current_stage_key:
        abort(422, ONLY_CURRENT_STAGE_MSG)
    files = request.files.getlist("photos")
    if not files:
        abort(422, "Choose at least one photo")
    stage = _stage_or_create(project, stage_key)
    for f in files:
        try:
            filename = save_upload(f, "project_stages", allowed=IMAGE_TYPES)
        except UploadError as err:
            abort(422, err.message)
        stage.photos.append(ProjectStagePhoto(filename=filename))
    db.session.commit()
    return jsonify(_detail(project)), 201


@bp.delete("/api/projects/<int:project_id>/stages/<stage_key>/photos/<int:photo_id>")
def delete_stage_photo(project_id, stage_key, photo_id):
    if not g.user.is_admin:
        abort(403, "Only the admin can remove a project's progress photos.")
    project = _project_or_404(project_id)
    if stage_key not in PROJECT_STAGE_KEYS:
        abort(404)
    if stage_key != project.current_stage_key:
        abort(422, ONLY_CURRENT_STAGE_MSG)
    stage = _stage_or_404(project, stage_key)
    photo = next((p for p in (stage.photos if stage else []) if p.id == photo_id), None)
    if photo is None:
        abort(404)
    delete_upload("project_stages", photo.filename)
    stage.photos.remove(photo)
    db.session.commit()
    return jsonify(_detail(project))


@bp.delete("/api/projects/<int:project_id>")
def delete_project(project_id):
    """TEMPORARY - lets the admin clear out wrong or test projects while old work is being backfilled.
    Remove this route and the Delete project button once the backfill is done. Its payment schedule goes
    with it; attendance that pointed at it stays, with no project; a won lead it came from can be made
    into a project again."""
    if not g.user.is_admin:
        abort(403, "Only the admin can delete a project.")
    project = _project_or_404(project_id)
    project_cash.forget_project(project.id, g.user.code)
    db.session.delete(project)
    db.session.commit()
    return "", 204


# ---------- material requests (kohal, 2026-10-16, updated 2026-10-17, 2026-10-19, 2026-10-20) ----------
#
# Asking for material against a project - or asking for some of it back (kohal, 2026-10-20: "whatever
# material is requested by the site supervisor, some of them are not used in the project, so there should
# be a return to inventory request as well but the quantity and material source will be whatever is present
# in the project") - lives here, gated by the Projects module like everything else on this page. Approving
# either doesn't, any more - see app/inventory.py's own Material requests tab (material_requests/
# approve_material_request there) - anyone with Inventory access can, except whoever asked for it in the
# first place (kohal, 2026-10-19: "creator user cannot be approval"), and recording who physically handled
# it, how, and when is an Inventory-side action either way. This project page just shows what's pending,
# read-only, and lets anyone who can see the project ask for more or send some back.

def _can_request_adhoc_material(user) -> bool:
    """Material for an adhoc project (kohal, 2026-10-30: "only project manager or accountant or admin can request
    for these materials from inventory") - narrower than a normal project, where anyone who can see it may ask."""
    return user.is_admin or user.role_key in PROJECT_MANAGER_ROLE_KEYS or user.role_key == "accounts"


def _material_request_dict(movement):
    d = movement.to_dict()
    d["material_name"] = movement.material.name
    d["material_code"] = movement.material.code
    d["unit"] = movement.material.unit
    return d


def _net_issued(project_id, material_id):
    """How much of this material is still out at this project right now - approved issues minus whatever's
    already been approved back, both scoped to this project+material. Caps a return request so it can never
    ask for more than the project could possibly still be holding."""
    out_qty = (db.session.query(func.coalesce(func.sum(MaterialMovement.quantity), 0))
               .filter_by(project_id=project_id, material_id=material_id, kind="out", status="approved").scalar())
    in_qty = (db.session.query(func.coalesce(func.sum(MaterialMovement.quantity), 0))
              .filter_by(project_id=project_id, material_id=material_id, kind="in", status="approved").scalar())
    return Decimal(out_qty) - Decimal(in_qty)


@bp.get("/api/projects/<int:project_id>/material-requests")
def material_requests(project_id):
    """Pending (not yet approved or rejected) issue and return requests for this project, the active
    material list to request from, and - for the return form specifically - only materials this project
    actually still has some of (kohal: "the quantity and material source will be whatever is present in
    the project"), each with how much of it could still be sent back."""
    project = _project_or_404(project_id)
    pending = (MaterialMovement.query.filter_by(project_id=project.id, status="pending")
               .filter(MaterialMovement.kind.in_(("out", "in")))
               .order_by(MaterialMovement.created_at).all())
    issued_material_ids = {
        mv.material_id for mv in
        MaterialMovement.query.filter_by(project_id=project.id, kind="out", status="approved")
    }
    returnable = []
    for material_id in issued_material_ids:
        cap = _net_issued(project.id, material_id)
        if cap <= 0:
            continue
        material = db.session.get(Material, material_id)
        if material is None:
            continue
        returnable.append({"id": material.id, "code": material.code, "name": material.name,
                            "unit": material.unit, "returnable_qty": float(cap)})
    returnable.sort(key=lambda r: r["name"])
    qty_map = inv.store_quantities()
    return jsonify(
        requests=[_material_request_dict(mv) for mv in pending],
        # store_stock: what each store holds of it ({store id: quantity}), so the form can show and check the store picked (kohal, 2026-12-13).
        stores=inv.stores_for_client(),
        materials=[{"id": m.id, "code": m.code, "name": m.name, "unit": m.unit, "stock_qty": float(m.stock_qty),
                    "store_stock": {str(sid): float(q) for sid, q in inv.stock_by_store(m, qty_map).items()}}
                   for m in Material.query.filter_by(is_active=True).order_by(Material.name)],
        returnable_materials=returnable,
        # Whether the signed-in person may ask for (or return) material on this project, and - for an adhoc
        # project - what its order lists, so the request form can offer those items to pick from.
        can_request=False if project.managed_by_others else (_can_request_adhoc_material(g.user) if project.client.is_adhoc else True),
        managed_by_others=project.managed_by_others,
        adhoc_items=[i.to_dict() for i in project.adhoc_items] if project.client.is_adhoc else [],
    )


@bp.post("/api/projects/<int:project_id>/material-requests")
def request_material(project_id):
    """Ask for material to be issued to this project, or sent back from it (kohal, 2026-10-20: "there
    should be a return to inventory request as well") - `kind: "in"` for a return, anything else (or left
    out) defaults to the usual issue request. Always waits for someone else to approve it from Inventory's
    own Material requests tab (kohal, 2026-10-19: "it should not be auto approved... creator user cannot be
    approval") - no self-approval shortcut here any more, not even for whoever already has Inventory access
    themselves; see app/inventory.py's approve_material_request, which also refuses the requester their own
    approval if they try it directly."""
    project = _project_or_404(project_id)
    if project.managed_by_others:
        abort(409, "This project is run by another team - material can't be requested or returned here. Add its costs under Expense.")
    if project.client.is_adhoc and not _can_request_adhoc_material(g.user):
        abort(403, "Only a project manager, the accountant or the admin can request material for an adhoc project.")
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")

    kind = "in" if payload.get("kind") == "in" else "out"
    if kind == "out" and project.client.is_adhoc:
        # An adhoc project only asks for what its own order lists (kohal, 2026-10-30: "material should be already
        # filled and should not be able to change") - the material is fixed to one of the order's items.
        allowed = {i.fe_type.strip().lower() for i in project.adhoc_items}
        raw_pick = payload.get("material_id")
        picked = db.session.get(Material, int(raw_pick)) if str(raw_pick).isdigit() else None
        chosen = (picked.name if picked else str(payload.get("material_name") or "")).strip().lower()
        if chosen not in allowed:
            return jsonify(error="Check the highlighted fields", fields={"material_id": "Choose one of this order's items"}), 422
    f = Fields(payload)
    f.money("quantity", nullable=False)
    f.text("note", 200)
    inv.store_field(payload, f)             # which store it comes from (an issue) or goes back to (a return) - kohal, 2026-12-13
    errors = f.errors
    store_id = f.data.get("store_id")

    material = None
    raw_id = payload.get("material_id")
    if str(raw_id).isdigit():
        material = db.session.get(Material, int(raw_id))
    if (material is None or not material.is_active) and kind == "out":
        # Asking for something that isn't in the catalog at all yet (kohal, 2026-10-21: "if the requested
        # material is not present in inventory, its showing this error, it shouldnt... it should go to
        # inventory restock") - add it on the spot rather than refusing the request outright, with nothing
        # on hand (0 stock), so it surfaces on Restock exactly like any other shortfall (see
        # app/inventory.py's _restock_rows) for someone with Inventory access to actually buy and stock it.
        # A return can't do this - there's nothing to send back of something that was never issued.
        raw_name = str(payload.get("material_name") or "").strip()[:120]
        if raw_name:
            existing = Material.query.filter(func.lower(Material.name) == raw_name.lower()).first()
            if existing is not None:
                existing.is_active = True
                material = existing
            else:
                # avg_rate/stock_qty set explicitly, not left to their column defaults - those only apply
                # at INSERT time, and rate = material.avg_rate just below needs a real number right now.
                material = Material(name=raw_name, is_active=True, avg_rate=Decimal("0"), stock_qty=Decimal("0"))
                db.session.add(material)
    if material is None or not material.is_active:
        errors["material_id"] = "Pick a material"

    qty = f.data.get("quantity")
    if qty is None:
        errors.setdefault("quantity", "Enter a quantity greater than 0")
    elif qty == 0:
        errors["quantity"] = "Quantity can't be zero"
    elif qty < 0:
        errors["quantity"] = "Enter a quantity greater than 0"
    elif kind == "out" and project.client.is_adhoc and material is not None and store_id and qty > inv.stock_at(material, store_id):
        # An adhoc order can only ask for what is in stock (kohal, 2026-10-31: "if the quantity tried is not present
        # in stock, it should throw error and not request") - in the store it is asked from.
        held = inv.stock_at(material, store_id)
        errors["quantity"] = " ".join(f"Only {float(held):g} {material.unit or ''} in stock{inv.at_store(store_id)}".split())
    elif kind == "in" and material is not None:
        # Unlike an issue - asking for more than what's in stock is fine there, that's the point of a
        # request someone else has to approve (kohal, 2026-10-17) - a return can't claim more than the
        # project could possibly still be holding (kohal, 2026-10-20: "whatever is present in the
        # project").
        cap = _net_issued(project.id, material.id)
        if qty > cap:
            errors["quantity"] = f"Only {cap} {material.unit or ''} from this project can be returned".strip()
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422

    rate = material.avg_rate
    movement = MaterialMovement(
        material=material, kind=kind, quantity=qty, rate=rate, amount=qty * rate, store_id=store_id,
        project_id=project.id, note=f.data.get("note", ""), entry_date=today_local(),
        created_by_code=g.user.code, requested=True,
        **inv._status_fields(False),
    )
    db.session.add(movement)
    db.session.commit()
    return jsonify(request=_material_request_dict(movement)), 201


# ---------- commission (kohal, 2026-10-18) ----------
#
# "the person assigned to [Project manager Chandrapur] gets commission on the negotiated amount of the
# project... in payment subtab under project, i need to enter what percentage of commission was given to
# whom and that should go towards project expense" - the first kind of ProjectExpense; see that model's own
# docstring for why it's one table rather than a commission-only one. Moved from the Payment tab to its own
# Expense tab (kohal, 2026-10-20), alongside the computed daily-wage figures from _wage_expenses - these
# routes themselves are unchanged, only where the frontend shows the form.

def _commission_workers():
    """Every employee, offered as suggestions while typing who a commission went to - anyone else can be typed in too."""
    return Worker.query.order_by(Worker.name).all()


def _expense_fields(payload):
    """worker (a Worker in the commission role or a salaried one), amount, entry_date and note from the request - shared by
    add_expense and update_expense. Returns (worker, amount, data, errors); amount is a Decimal or None. The commission is a rupee
    amount since 2026-11-08 (kohal: "for Commission, have amount instead of percentage field")."""
    f = Fields(payload)
    f.date("entry_date")
    f.text("note", 2000)
    errors = f.errors

    # Given to anyone, by name (kohal, 2026-11-09: "the person should be a text name and not a drop down. commission can be any
    # person outside org as well"); worker_id comes along only when one of the suggested employees was picked.
    worker = None
    raw_worker = payload.get("worker_id")
    if raw_worker not in (None, ""):
        worker = db.session.get(Worker, int(raw_worker)) if str(raw_worker).isdigit() else None
        if worker is None:
            errors["worker_id"] = "That employee isn't on the list any more"
    person_name = " ".join(str(payload.get("person_name") or "").split())
    if worker is None and not person_name and "worker_id" not in errors:
        errors["person_name"] = "Enter who it was given to"
    elif len(person_name) > 120:
        errors["person_name"] = "Keep the name under 120 characters"
    f.data["person_name"] = worker.name if worker is not None else person_name

    amount = None
    if payload.get("amount") in (None, ""):
        errors.setdefault("amount", "Enter the commission amount")
    else:
        amount = parse_money(payload.get("amount"), errors, "amount")
        if amount is not None and amount <= 0:
            errors["amount"] = "Enter an amount greater than 0"
            amount = None

    if not f.data.get("entry_date") and "entry_date" not in f.errors:
        f.data["entry_date"] = today_local()

    return worker, amount, f.data, errors


def _share(project, amount):
    """(percent, basis) - what share of the project's amount a commission comes to, kept for the record; 0 with no amount set."""
    basis = project.net_amount or Decimal("0")
    percent = min((amount * 100 / basis).quantize(Decimal("0.01")), Decimal("999.99")) if basis > 0 else Decimal("0")
    return percent, basis


def _own_cash(account, errors, key):
    """For anyone but the admin: the cash account this is paid from (kohal, 2026-12-16). None, with why in `errors`, when it can't be."""
    if account not in (None, ""):
        errors["payment_account"] = "Only the admin can choose a bank account"
    own = project_cash.cash_account_of(g.user)
    if own is None:
        errors.setdefault(key, project_cash.NO_CASH)
    return own


@bp.post("/api/projects/<int:project_id>/expenses")
def add_expense(project_id):
    """Record a commission for someone on this project - the total agreed; it is paid out in parts (add_commission_payment)."""
    project = _project_or_404(project_id)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    worker, amount, data, errors = _expense_fields(payload)
    # Part of it can be paid right away, from an account (kohal, 2026-11-11: "add the account selection field back" to Add commission):
    # "paid_now" and "payment_account" together record the first part, dated the commission's own date.
    paid_now = own = None
    account = payload.get("payment_account")
    if payload.get("paid_now") not in (None, ""):
        paid_now = parse_money(payload.get("paid_now"), errors, "paid_now")
        if paid_now is not None and paid_now <= 0:
            errors["paid_now"] = "Enter an amount greater than 0"
        elif paid_now is not None and amount is not None and paid_now > amount:
            errors["paid_now"] = "That is more than the commission"
        if not g.user.is_admin:
            own = _own_cash(account, errors, "paid_now")
        elif account not in PAYMENT_ACCOUNTS:
            errors["payment_account"] = "Choose the account it was paid from"
        if data.get("entry_date") and data["entry_date"] > today_local():
            errors["entry_date"] = "It can't be paid on a day that hasn't happened yet"
    elif account not in (None, ""):
        errors["paid_now"] = "Enter how much is paid now, or clear the account"
    if not errors and paid_now is not None and own is None and (short := spend_error(account, paid_now, data.get("entry_date"))):
        errors["paid_now"] = short
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    percent, basis = _share(project, amount)
    expense = ProjectExpense(
        project=project, kind="commission", worker=worker, person_name=data["person_name"], percent=percent, basis_amount=basis, amount=amount,
        entry_date=data["entry_date"], note=data.get("note", ""), created_by_code=g.user.code,
    )
    db.session.add(expense)
    if paid_now is not None and own is not None:          # waits for the admin; the commission itself is on record now
        db.session.flush()
        project_cash.ask(own, project, title=f"Commission · {data['person_name']}", amount=paid_now, entry_date=data["entry_date"],
                         commission_id=expense.id, created_by_code=g.user.code)
    elif paid_now is not None:
        db.session.add(CommissionPayment(expense=expense, amount=paid_now, paid_date=data["entry_date"], payment_account=account,
                                         created_by_code=g.user.code))
    db.session.commit()
    return jsonify(_detail(project)), 201


@bp.patch("/api/projects/<int:project_id>/expenses/<int:expense_id>")
def update_expense(project_id, expense_id):
    project = _project_or_404(project_id)
    expense = ProjectExpense.query.filter_by(id=expense_id, project_id=project.id, kind="commission").first()
    if expense is None:
        abort(404)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    worker, amount, data, errors = _expense_fields(payload)
    taken = expense.paid_total + project_cash.waiting_on(expense.id)
    if amount is not None and amount < taken:
        errors["amount"] = f"{taken:,.0f} has already been paid or is waiting for approval - the commission can't be less than that"
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    expense.worker = worker
    expense.person_name = data["person_name"]
    expense.amount = amount
    expense.percent, expense.basis_amount = _share(project, amount)
    expense.entry_date = data["entry_date"]
    expense.note = data.get("note", "")
    db.session.commit()
    return jsonify(_detail(project))


@bp.delete("/api/projects/<int:project_id>/expenses/<int:expense_id>")
def delete_expense(project_id, expense_id):
    project = _project_or_404(project_id)
    expense = ProjectExpense.query.filter_by(id=expense_id, project_id=project.id, kind="commission").first()
    if expense is None:
        abort(404)
    if expense.payments:
        abort(409, "Part of this commission has been paid - remove those payments first.")
    if project_cash.waiting_on(expense.id):
        abort(409, "A payment of this commission is waiting for approval.")
    db.session.delete(expense)
    db.session.commit()
    return jsonify(_detail(project))


# A commission paid in parts (kohal, 2026-11-08: "commission can be paid in parts to one person"): each part says how much, when
# and from which account - it shows there as a debit in Accounts. Never more than what is still owed.

@bp.post("/api/projects/<int:project_id>/expenses/<int:expense_id>/payments")
def add_commission_payment(project_id, expense_id):
    project = _project_or_404(project_id)
    expense = ProjectExpense.query.filter_by(id=expense_id, project_id=project.id, kind="commission").first()
    if expense is None:
        abort(404)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    f = Fields(payload)
    f.date("paid_date")
    f.text("note", 300)
    errors = f.errors
    amount = parse_money(payload.get("amount"), errors, "amount") if payload.get("amount") not in (None, "") else None
    remaining = expense.amount - expense.paid_total
    if not g.user.is_admin:          # nor can what is already waiting be asked for twice
        remaining -= project_cash.waiting_on(expense.id)
    if amount is None and "amount" not in errors:
        errors["amount"] = "Enter the amount paid"
    elif amount is not None and amount <= 0:
        errors["amount"] = "Enter an amount greater than 0"
    elif amount is not None and amount > remaining:
        errors["amount"] = f"Only {remaining:,.0f} is still owed" if remaining > 0 else "This commission is fully paid"
    own = None
    if not g.user.is_admin:
        own = _own_cash(payload.get("payment_account"), errors, "amount")
    elif payload.get("payment_account") not in PAYMENT_ACCOUNTS:
        errors["payment_account"] = "Choose the account it was paid from"
    paid_date = f.data.get("paid_date") or today_local()
    if paid_date > today_local():
        errors["paid_date"] = "That day hasn't happened yet"
    if not errors and own is None and (short := spend_error(payload["payment_account"], amount, paid_date)):
        errors["amount"] = short
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    if own is not None:
        project_cash.ask(own, project, title=f"Commission · {expense.given_to}", amount=amount, entry_date=paid_date,
                         note=f.data.get("note", ""), commission_id=expense.id, created_by_code=g.user.code)
    else:
        db.session.add(CommissionPayment(expense=expense, amount=amount, paid_date=paid_date, payment_account=payload["payment_account"],
                                         note=f.data.get("note", ""), created_by_code=g.user.code))
    db.session.commit()
    return jsonify(_detail(project)), 201


@bp.delete("/api/projects/<int:project_id>/expenses/<int:expense_id>/payments/<int:payment_id>")
def delete_commission_payment(project_id, expense_id, payment_id):
    if not g.user.is_admin:          # removing one puts money back where it came from
        abort(403, "Only the admin can remove a payment.")
    project = _project_or_404(project_id)
    payment = (CommissionPayment.query.join(ProjectExpense)
               .filter(CommissionPayment.id == payment_id, ProjectExpense.id == expense_id, ProjectExpense.project_id == project.id,
                       ProjectExpense.kind == "commission").first())
    if payment is None:
        abort(404)
    if (funded := project_cash.funding(CashPurchase.commission_payment_id, payment.id)) is not None:
        project_cash.give_back(funded, g.user.code)
    db.session.delete(payment)
    db.session.commit()
    return jsonify(_detail(project))


# ---------- plain expenses on a project (kohal, 2026-11-14, every project since 2026-12-16) ----------
#
# Transportation, travelling, core cutting and the rest: which kind, what it was for, who it was paid to (optional), how much, the day,
# and - when picked - the account it was paid from, which makes it a debit there in Accounts (one CommissionPayment, see ProjectExpense).
# They began as the tally of a project another team runs, hence the routes' name.

def _tally_fields(payload):
    """(amount, account, data, errors) for a plain expense - its kind, what it was for, who it went to, how much, when, and the account it
    came from. The kind says enough on its own, except "Misc expenses", which needs a few words."""
    f = Fields(payload)
    f.text("note", 300)
    f.text("person_name", 120)
    f.date("entry_date")
    errors = f.errors
    category = payload.get("category")
    if category not in PROJECT_EXPENSE_CATEGORIES:
        errors["category"] = "Choose the kind of expense"
    f.data["category"] = category
    if category == "Misc expenses" and not f.data.get("note") and "note" not in errors:
        errors["note"] = "Enter what the expense was for"
    amount = None
    if payload.get("amount") in (None, ""):
        errors.setdefault("amount", "Enter the amount")
    else:
        amount = parse_money(payload.get("amount"), errors, "amount")
        if amount is not None and amount <= 0:
            errors["amount"] = "Enter an amount greater than 0"
            amount = None
    account = payload.get("payment_account") or None
    if account is not None and account not in PAYMENT_ACCOUNTS:
        errors["payment_account"] = "Choose the account it was paid from"
    if not f.data.get("entry_date") and "entry_date" not in errors:
        f.data["entry_date"] = today_local()
    if account and f.data.get("entry_date") and f.data["entry_date"] > today_local():
        errors["entry_date"] = "It can't be paid on a day that hasn't happened yet"
    return amount, account, f.data, errors


def _tally_or_404(project, expense_id):
    expense = ProjectExpense.query.filter_by(id=expense_id, project_id=project.id, kind="expense").first()
    if expense is None:
        abort(404)
    return expense


def _expense_keepers_only():
    """Entering these is the admin's, the accountant's and a project manager's (kohal, 2026-12-16 and 2026-12-18). Anyone but the admin's waits
    for the admin's approval and comes out of their own cash (app/project_cash.py)."""
    if not can_add_project_expenses(g.user):
        abort(403, "Only the admin, accountant or a project manager can add expenses.")


def _admin_changes_only():
    """Once an expense is on a project, changing or removing it moves money, so it is the admin's."""
    if not g.user.is_admin:
        abort(403, "Only the admin can change or remove an expense.")


def _json_object():
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    return payload


@bp.post("/api/projects/<int:project_id>/tally-expenses")
def add_tally_expense(project_id):
    _expense_keepers_only()
    project = _project_or_404(project_id)
    payload = _json_object()
    amount, account, data, errors = _tally_fields(payload)
    own = None
    if not g.user.is_admin:
        own = _own_cash(payload.get("payment_account"), errors, "amount")
    elif not errors and account and (short := spend_error(account, amount, data["entry_date"])):
        errors["amount"] = short
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    if own is not None:
        project_cash.ask(own, project, title=data["category"], amount=amount, entry_date=data["entry_date"], note=data.get("note") or "",
                         category=data["category"], paid_to=data.get("person_name", ""), created_by_code=g.user.code)
        db.session.commit()
        return jsonify(_detail(project)), 201
    expense = ProjectExpense(project=project, kind="expense", person_name=data.get("person_name", ""), percent=Decimal("0"),
                             basis_amount=Decimal("0"), amount=amount, entry_date=data["entry_date"], note=data.get("note") or "",
                             category=data["category"], created_by_code=g.user.code)
    db.session.add(expense)
    if account:
        db.session.add(CommissionPayment(expense=expense, amount=amount, paid_date=data["entry_date"], payment_account=account,
                                         created_by_code=g.user.code))
    db.session.commit()
    return jsonify(_detail(project)), 201


@bp.patch("/api/projects/<int:project_id>/tally-expenses/<int:expense_id>")
def update_tally_expense(project_id, expense_id):
    _admin_changes_only()
    project = _project_or_404(project_id)
    expense = _tally_or_404(project, expense_id)
    amount, account, data, errors = _tally_fields(_json_object())
    paid = expense.payments[0] if expense.payments else None
    freed = paid.amount if paid is not None and paid.payment_account == account else 0      # an edit gives back what it already took
    funded = project_cash.funding(CashPurchase.project_expense_id, expense.id)
    if funded is not None and account:
        errors["payment_account"] = f"This was paid from {funded.account.worker.name}'s cash, so it can't also come out of an account"
    if not errors and account and (short := spend_error(account, amount, data["entry_date"], freed=freed)):
        errors["amount"] = short
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    expense.amount, expense.entry_date, expense.note = amount, data["entry_date"], data.get("note") or ""
    expense.category = data["category"]
    expense.person_name = data.get("person_name", "")
    payment = expense.payments[0] if expense.payments else None
    if account and payment is not None:
        payment.amount, payment.paid_date, payment.payment_account = amount, data["entry_date"], account
    elif account:
        db.session.add(CommissionPayment(expense=expense, amount=amount, paid_date=data["entry_date"], payment_account=account,
                                         created_by_code=g.user.code))
    elif payment is not None:
        db.session.delete(payment)
    if funded is not None:          # what the person's cash paid follows the correction
        funded.account.spent_total += amount - funded.amount
        funded.amount, funded.entry_date, funded.note = amount, data["entry_date"], (data.get("note") or "")[:500]
        funded.material_name = funded.expense_category = data["category"]
        funded.paid_to = data.get("person_name", "")
    db.session.commit()
    return jsonify(_detail(project))


@bp.delete("/api/projects/<int:project_id>/tally-expenses/<int:expense_id>")
def delete_tally_expense(project_id, expense_id):
    _admin_changes_only()
    project = _project_or_404(project_id)
    expense = _tally_or_404(project, expense_id)
    if (funded := project_cash.funding(CashPurchase.project_expense_id, expense.id)) is not None:
        project_cash.give_back(funded, g.user.code)
    db.session.delete(expense)          # its one payment goes with it, so the account is credited back
    db.session.commit()
    return jsonify(_detail(project))
