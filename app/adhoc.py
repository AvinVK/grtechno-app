"""Adhoc clients (kohal, 2026-10-30: "now we have to implement something called adhoc clients in client tab...
there will only be supply of extinguisher and refilling of extinguisher as service. single choice... once the
client is added, its respective adhoc project should also be added... primary key will be client's contact
number and should have option to select new or existing adhoc client").

An adhoc client is someone who buys extinguishers or has them refilled now and then - not a lead that was won
and fitted out. They live in their own list on the Clients tab (Client.is_adhoc) and are told apart by their
contact number, so adding an order for a number that's already there means picking the existing client.

Every order is one adhoc project for that client, filed under one of two services (constants.ADHOC_SERVICES):
- Refilling of FE: per line the FE type, weight, quantity, rate and the refilling, HPT and expiry dates, plus a
  remark.
- Supply of FE and Retail sale: per line the FE type or fire material, weight/spec, quantity and rate.
The project's value is the total of quantity x rate over its lines, so its Payment tab works like any other
project's. Its lines can be edited, and more added, afterwards."""

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, g, jsonify, request
from sqlalchemy import func

from .auth import visible_clients, visible_projects
from .constants import ADHOC_GST_RATES, ADHOC_SERVICES, ADHOC_STATUSES, PAYMENT_ACCOUNTS
from .extensions import db
from .models import AdhocItem, Client, Material, MaterialMovement, Project, ProjectPayment, Service, settings_for_client, utcnow
from .modules import has_module
from .timeutil import today_local
from .validation import Fields, api_errors

bp = Blueprint("adhoc", __name__)
api_errors(bp)

SERVICE_BY_KEY = {key: (label, service_name) for key, label, service_name in ADHOC_SERVICES}
MAX_ITEMS = 100
MAX_QTY = 100_000
MAX_RATE = Decimal("10000000")


@bp.before_request
def _adhoc_access():
    # Anyone who works with clients or with projects - the order form lives on Clients, the items on a project.
    if not (has_module(g.user, "clients") or has_module(g.user, "projects")):
        abort(403, "You don't have access to this.")


def _digits(phone) -> str:
    """The last 10 digits of a phone number (+91, 0, spaces and dashes don't matter) - '' if it isn't a plausible
    10-digit mobile number. Same rule as clients._phone_userid."""
    import re
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) > 10:
        digits = digits[-10:]
    return digits if len(digits) == 10 else ""


def _adhoc_client_by_phone(digits: str):
    """The adhoc client with this contact number, if any - looked up over every adhoc client rather than in the
    database, since the number is stored encrypted."""
    for c in Client.query.filter_by(is_adhoc=True).all():
        if _digits(c.phone) == digits:
            return c
    return None


def _service_for(key):
    label, service_name = SERVICE_BY_KEY[key]
    service = Service.query.filter(func.lower(Service.name) == service_name.lower()).first()
    if service is None:
        service = Service(name=service_name)
        db.session.add(service)
        db.session.flush()
    return service


def stock_options():
    """The inventory items an order's supply lines are picked from - same shape as the request-material list."""
    return [{"id": m.id, "code": m.code, "name": m.name, "unit": m.unit, "stock_qty": float(m.stock_qty)}
            for m in Material.query.filter_by(is_active=True).order_by(Material.name)]


def _clean_charges(payload):
    """Installation and transportation charges - optional, blank means none."""
    f = Fields(payload)
    f.money("installation_charge", nullable=False)
    f.money("transport_charge", nullable=False)
    return (f.data.get("installation_charge", Decimal("0.00")), f.data.get("transport_charge", Decimal("0.00")), f.errors)


def _clean_items(raw, kind):
    """The order's lines, checked. Returns (items, errors) - errors keyed 'items' for the whole list or
    'items.<n>.<field>' for one box, so the form can put each message under the right field."""
    errors = {}
    if not isinstance(raw, list) or not raw:
        return [], {"items": "Add at least one item"}
    if len(raw) > MAX_ITEMS:
        return [], {"items": f"At most {MAX_ITEMS} items in one order"}
    items = []
    stocked = {m["name"].strip().lower() for m in stock_options()} if kind == "supply" else set()
    for n, row in enumerate(raw):
        row = row if isinstance(row, dict) else {}
        f = Fields(row)
        f.text("fe_type", 120, required=True, label="the FE type" if kind == "refilling" else "the FE type or fire material")
        if kind == "refilling":
            f.text("weight", 60, required=True, label="the weight")
        f.text("remark", 400)
        for key, message in f.errors.items():
            errors[f"items.{n}.{key}"] = message
        # A supplied item is picked from inventory (kohal, 2026-10-31) - its name already says the size.
        if kind == "supply" and "fe_type" not in f.errors and f.data.get("fe_type", "").strip().lower() not in stocked:
            errors[f"items.{n}.fe_type"] = "Choose the item from inventory"
        try:
            gst = Decimal(str(row.get("gst_percent") if row.get("gst_percent") not in (None, "") else 0).strip())
            if gst not in [Decimal(r) for r in ADHOC_GST_RATES]:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            errors[f"items.{n}.gst_percent"] = "Choose a GST rate"
            gst = None
        try:
            qty = int(str(row.get("qty")).strip())
            if not 1 <= qty <= MAX_QTY:
                raise ValueError
        except (TypeError, ValueError):
            errors[f"items.{n}.qty"] = f"Enter a whole number from 1 to {MAX_QTY}"
            qty = None
        try:
            rate = Decimal(str(row.get("rate")).strip())
            if not rate.is_finite() or rate < 0 or rate > MAX_RATE:
                raise InvalidOperation
            rate = rate.quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            errors[f"items.{n}.rate"] = "Enter the selling price as a number"
            rate = None
        item = {"fe_type": f.data.get("fe_type", ""), "weight": f.data.get("weight", ""), "qty": qty, "rate": rate, "gst_percent": gst,
                "remark": f.data.get("remark", ""), "refill_date": None, "hpt_date": None, "expiry_date": None}
        if kind == "refilling":
            # Every box but the remark is required (kohal, 2026-10-30: "these should also be mandatory").
            for key in ("refill_date", "hpt_date", "expiry_date"):
                raw_date = row.get(key)
                if raw_date in (None, ""):
                    errors[f"items.{n}.{key}"] = "This field is required"
                    continue
                try:
                    item[key] = date.fromisoformat(str(raw_date))
                except ValueError:
                    errors[f"items.{n}.{key}"] = "Pick a valid date"
            if item["refill_date"] and item["expiry_date"] and item["expiry_date"] < item["refill_date"]:
                errors[f"items.{n}.expiry_date"] = "The expiry date can't be before the refilling date"
        items.append(item)
    return items, errors


def requested_names(project):
    """Lower-cased names of the order's items whose material has been requested (waiting or issued) - those lines
    are locked (kohal, 2026-10-31: "once the material is requested, that item should be locked")."""
    names = set()
    for m in MaterialMovement.query.filter_by(project_id=project.id, kind="out").all():
        if m.status in ("pending", "approved"):
            names.add(m.material.name.strip().lower())
    return names


def _locked_changed(project, items):
    """True if a requested line was edited, removed or replaced: the submitted lines must still hold each one exactly."""
    locked = requested_names(project)
    def sig(fe_type, qty, rate, gst):
        return (fe_type.strip().lower(), int(qty), Decimal(rate), Decimal(gst))
    have = [sig(i["fe_type"], i["qty"], i["rate"], i["gst_percent"]) for i in items]
    for line in project.adhoc_items:
        if line.fe_type.strip().lower() in locked:
            want = sig(line.fe_type, line.qty, line.rate, line.gst_percent)
            if want in have:
                have.remove(want)
            else:
                return True
    return False


def _fill(project, items, installation=Decimal("0.00"), transport=Decimal("0.00")):
    """Replace a project's lines and bring its value in line with them: every line with its GST, plus the
    installation and transportation charges."""
    project.adhoc_items = [AdhocItem(position=i, **item) for i, item in enumerate(items, start=1)]
    project.installation_charge, project.transport_charge = installation, transport
    project.estimated_amount = (sum((i.amount for i in project.adhoc_items), Decimal("0")) + installation + transport).quantize(Decimal("0.01"))


def stage_info(project):
    """Where an adhoc order stands, in four stages (kohal, 2026-10-31):
    1 Details - the customer and the items are filled in.
    2 Material - every item has been issued from inventory. An item that is short waits here: its request sits in
      inventory's Material requests and, for the shortfall, on Restock - the same flow as any project's request.
    3 Payment - what the order is worth has been received.
    4 Billed - marked by hand once 1-3 are done; until then the order is Unbilled.
    Worked out from the order itself, so nothing about the stages is stored but the final status."""
    wanted = {}
    for item in project.adhoc_items:
        key = item.fe_type.strip().lower()
        name, qty = wanted.get(key, (item.fe_type.strip(), 0))
        wanted[key] = (name, qty + item.qty)
    moves = MaterialMovement.query.filter_by(project_id=project.id, kind="out").all()
    rows = []
    for key, (name, needed) in wanted.items():
        issued = sum((m.quantity for m in moves if m.status == "approved" and m.material.name.strip().lower() == key), Decimal("0"))
        pending = sum((m.quantity for m in moves if m.status == "pending" and m.material.name.strip().lower() == key), Decimal("0"))
        material = Material.query.filter(func.lower(Material.name) == key).first()
        rows.append({
            "name": name, "needed": needed, "issued": float(issued), "pending": float(pending),
            "in_stock": float(material.stock_qty) if material else 0.0, "unit": material.unit if material else "",
            "to_request": max(0.0, float(Decimal(needed) - issued - pending)),
            "done": issued >= needed,
        })
    net = project.net_amount
    details_done = bool(project.adhoc_items)
    material_done = bool(rows) and all(r["done"] for r in rows)
    payment_done = net is not None and net > 0 and project.paid_amount >= net
    billed = project.status == "billed"
    return {
        "materials": rows,
        "waiting_on_stock": any(not r["done"] and r["pending"] > 0 for r in rows),
        "paid": float(project.paid_amount), "total": float(net) if net is not None else None,
        "payments": [{"id": p.id, "amount": float(p.amount), "mode": p.mode,
                      "paid_date": p.paid_date.isoformat() if p.paid_date else None}
                     for p in project.payments if p.paid_date is not None],
        "stages": [
            # Requesting the material is part of stage 1 (kohal, 2026-10-31: the separate stage is not needed) - it is
            # done once the details are in and every item has been issued.
            {"key": "details", "label": "Fill details and request material", "done": details_done and material_done},
            {"key": "payment", "label": "Payment details", "done": payment_done},
            {"key": "billed", "label": "Mark as billed", "done": billed},
        ],
        "material_done": material_done,
        "can_bill": details_done and material_done and payment_done and not billed,
    }


def _adhoc_kind(project):
    """'refilling' or 'supply' - which of the two services this adhoc project is filed under."""
    names = {s.name.lower() for s in project.services}
    for key, _label, service_name in ADHOC_SERVICES:
        if service_name.lower() in names:
            return key
    return "supply"


@bp.get("/api/adhoc/clients")
def list_adhoc_clients():
    """Every adhoc client, for choosing an existing one by name or contact number."""
    rows = Client.query.filter_by(is_adhoc=True).order_by(Client.name).all()
    return jsonify(clients=[{"id": c.id, "name": c.name, "phone": _digits(c.phone) or c.phone, "address": c.address,
                              "orders": len(c.projects)} for c in rows],
                   services=[{"key": k, "label": label} for k, label, _ in ADHOC_SERVICES],
                   materials=stock_options(), gst_rates=ADHOC_GST_RATES,
                   currency=settings_for_client()["currency"])


@bp.post("/api/adhoc/orders")
def create_order():
    """A new order: for a brand-new adhoc client (name, address, contact number) or an existing one (client_id).
    Creates the client when it is new, plus the adhoc project with its lines."""
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    errors = {}

    service_key = payload.get("service")
    if service_key not in SERVICE_BY_KEY:
        errors["service"] = "Choose supply or refilling"
    items, item_errors = _clean_items(payload.get("items"), service_key if service_key in SERVICE_BY_KEY else "supply")
    errors.update(item_errors)
    installation, transport, charge_errors = _clean_charges(payload)
    errors.update(charge_errors)

    client = None
    raw_id = payload.get("client_id")
    if raw_id not in (None, ""):
        try:
            client = visible_clients().filter(Client.id == int(raw_id), Client.is_adhoc.is_(True)).first()
        except (TypeError, ValueError):
            client = None
        if client is None:
            errors["client_id"] = "Choose an adhoc client from the list"
    else:
        f = Fields(payload)
        f.text("name", 160, required=True, label="the client's name")
        f.text("address", 400, required=True, label="the address")
        f.text("phone", 40, required=True, label="the contact number")
        errors.update(f.errors)
        digits = _digits(f.data.get("phone"))
        if "phone" not in errors:
            if not digits:
                errors["phone"] = "Enter a 10-digit contact number"
            elif _adhoc_client_by_phone(digits) is not None:
                errors["phone"] = "There is already an adhoc client with this contact number - choose them as an existing client"
        if not errors:
            client = Client(name=f.data["name"], address=f.data["address"], phone=digits, is_adhoc=True, owner_code=g.user.code)
            db.session.add(client)

    if errors:
        db.session.rollback()
        return jsonify(error="Check the highlighted fields", fields=errors), 422

    label, _service_name = SERVICE_BY_KEY[service_key]
    project = Project(
        client=client, title=f"{label} · {today_local().strftime('%d %b %Y')}", site_name=client.name,
        site_address=client.address, status=ADHOC_STATUSES[0], owner_code=g.user.code,
        work_category=_service_name, services=[_service_for(service_key)],
    )
    _fill(project, items, installation, transport)
    db.session.add(project)
    db.session.commit()
    return jsonify(client_id=client.id, project_id=project.id), 201


@bp.put("/api/adhoc/projects/<int:project_id>/items")
def replace_items(project_id):
    """Change the lines of an adhoc project (edit, remove, add more) - the project's value follows."""
    project = visible_projects().filter(Project.id == project_id).first()
    if project is None or not project.client.is_adhoc:
        abort(404)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    items, errors = _clean_items(payload.get("items"), _adhoc_kind(project))
    installation, transport, charge_errors = _clean_charges(payload)
    errors.update(charge_errors)
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    if _locked_changed(project, items):
        abort(409, "An item whose material has been requested is locked - it can't be changed or removed.")
    _fill(project, items, installation, transport)
    db.session.commit()
    return jsonify(items=[i.to_dict() for i in project.adhoc_items], estimated_amount=float(project.estimated_amount),
                   kind=_adhoc_kind(project), currency=settings_for_client()["currency"])


@bp.post("/api/adhoc/projects/<int:project_id>/bill")
def mark_billed(project_id):
    """The last stage: mark the order Billed (and closed). Only once the details, material and payment stages are
    done - the order stays Unbilled until then."""
    project = visible_projects().filter(Project.id == project_id).first()
    if project is None or not project.client.is_adhoc:
        abort(404)
    if project.status == "billed":
        return jsonify(error="This order is already billed."), 409
    info = stage_info(project)
    if not info["material_done"]:
        abort(422, "Issue the material from inventory first.")
    if not info["stages"][1]["done"]:
        abort(422, "The payment has not been fully received yet.")
    project.status = "billed"
    project.completed_at = utcnow()
    db.session.commit()
    return jsonify(status=project.status, adhoc=stage_info(project))


def _open_adhoc_or_404(project_id):
    project = visible_projects().filter(Project.id == project_id).first()
    if project is None or not project.client.is_adhoc:
        abort(404)
    if project.status == "billed":
        abort(409, "This order is billed and closed.")
    return project


@bp.post("/api/adhoc/projects/<int:project_id>/payments")
def add_payment(project_id):
    """Stage 3: record money received on the order - how much, into which account, and when. It can't be more
    than what is still owed."""
    project = _open_adhoc_or_404(project_id)
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    f = Fields(payload)
    f.money("amount", nullable=False)
    f.date("paid_date")
    errors = dict(f.errors)
    amount = f.data.get("amount")
    owed = (project.net_amount or Decimal("0")) - project.paid_amount
    if "amount" not in errors:
        if amount is None or amount <= 0:
            errors["amount"] = "Enter an amount greater than 0"
        elif amount > owed:
            errors["amount"] = f"Only {owed} is still to be received"
    if payload.get("mode") not in PAYMENT_ACCOUNTS:
        errors["mode"] = "Choose the account it was received in"
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    project.payments.append(ProjectPayment(
        label="Received", amount=amount, mode=payload["mode"], paid_date=f.data.get("paid_date") or today_local(),
        position=len(project.payments) + 1, recorded_at=utcnow()))
    db.session.commit()
    return jsonify(adhoc=stage_info(project)), 201


@bp.delete("/api/adhoc/projects/<int:project_id>/payments/<int:payment_id>")
def remove_payment(project_id, payment_id):
    project = _open_adhoc_or_404(project_id)
    payment = next((p for p in project.payments if p.id == payment_id), None)
    if payment is None:
        abort(404)
    project.payments.remove(payment)
    db.session.commit()
    return jsonify(adhoc=stage_info(project))
