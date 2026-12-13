"""Inventory (admin only, for now - see reference_data.ADMIN_ONLY_MODULES): materials bought in bulk and
issued out to projects as they're used.

Stock and its cost live on the Material row (stock_qty, avg_rate), moved only through MaterialMovement
entries - never edited directly, so the two always add up:
  - stock-in (a purchase or receipt): quantity and rate are both given; the new quantity adds to stock_qty,
    and avg_rate becomes the weighted average of what was already in stock and what just came in.
  - issue (material used on a project): quantity only - it draws down stock_qty at the average rate
    already on the row, so the project's cost reflects what the stock actually cost, not a guess.

Stores (kohal, 2026-12-13: Nagpur store, Dhanbad store, Virtual local store): every movement says which store it moved in to or out of.
Each store keeps its own quantity and average cost, and an issue draws down at its own store's average and can never take more than
that store holds (_replay). stock_qty / avg_rate on the Material are the totals across stores - the quantity added up, the average
cost weighted by what each store holds. How much each store holds is worked out from the approved entries (store_state), not stored.
"""

import json
import re
from datetime import datetime
from decimal import Decimal

from flask import Blueprint, g, jsonify, render_template, request
from werkzeug.exceptions import abort

from .auth import can_approve_stock_in, visible_projects
from .extensions import db
from .modules import check_module
from .accounts import spend_error
from .constants import PAYMENT_ACCOUNTS
from .models import (
    DEFAULT_STORE_ID, Material, MaterialMovement, MaterialUnit, Project, Store, Supplier, SupplierPayment, Worker, settings_for_client, utcnow,
)
from .timeutil import to_local, today_local
from .uploads import DOCUMENT_TYPES, UploadError, delete_upload, save_upload
from .validation import Fields, api_errors

bp = Blueprint("inventory", __name__)
api_errors(bp)

FREQUENCY_CHOICES = ("", "every_project", "special_project", "occasional")
USED_IN_MAX_ITEMS = 10
# A fixed set of suggestions for "how it was transported" - free text is still accepted (see
# _transport_fields), same "pick one or type your own" shape as Unit.
TRANSPORT_MODES = ("Own vehicle", "Company vehicle", "Courier", "Hand carried")


@bp.before_request
def _inventory_service():
    check_module("inventory")


def _payload():
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    return payload


def _material_or_404(material_id: int) -> Material:
    material = db.session.get(Material, material_id)
    if material is None:
        abort(404)
    return material


def _movement_or_404(material: Material, movement_id: int) -> MaterialMovement:
    movement = next((mv for mv in material.movements if mv.id == movement_id), None)
    if movement is None:
        abort(404)
    return movement


def stores_for_client() -> list:
    return [s.to_dict() for s in Store.query.order_by(Store.sort_order, Store.id).all()]


def store_name(store_id) -> str:
    store = db.session.get(Store, store_id) if store_id else None
    return store.name if store else ""


def at_store(store_id) -> str:
    """" at Dhanbad store" for any store but the default one - the older wording ("Only 5 in stock") stays as it was for Nagpur."""
    return "" if store_id in (None, DEFAULT_STORE_ID) else f" at {store_name(store_id)}"


def store_field(payload, f, *, default=DEFAULT_STORE_ID):
    """The store a movement is in or out of, from `store_id` in the request (kohal, 2026-12-13). Left out, it is the default store when
    `default` is given (a new entry from an older client) - or untouched when `default` is None (an edit that doesn't mention it)."""
    raw = payload.get("store_id")
    if raw in (None, ""):
        if default is not None:
            f.data["store_id"] = default
        return
    store = db.session.get(Store, int(raw)) if str(raw).isdigit() else None
    if store is None:
        f.errors["store_id"] = "Pick a store"
    else:
        f.data["store_id"] = store.id


def _approved_in_order(material_id=None):
    """Every approved movement (one material's, or all), in the order stock really moved - see _recompute_material for why."""
    q = MaterialMovement.query.filter_by(status="approved")
    if material_id is not None:
        q = q.filter_by(material_id=material_id)
    return q.order_by(MaterialMovement.entry_date, MaterialMovement.approved_at, MaterialMovement.id).all()


def _replay(movements, *, apply=False):
    """Walk approved movements in order, keeping each store's own quantity and average cost - a stock-in blends its rate into that
    store's average, an issue draws down at that store's average. Returns {store_id: [quantity, average cost]}, and the material's
    totals (quantity, weighted average cost). With apply=True each issue is stamped with the rate and amount it drew down at, and one
    that takes more than its store holds raises _NegativeStock; otherwise that is just clamped (it is only being looked at)."""
    stores = {}
    last_avg = Decimal("0")
    for mv in movements:
        qty, avg = stores.setdefault(mv.store_id, [Decimal("0"), Decimal("0")])
        if mv.kind == "in":
            new_qty = qty + mv.quantity
            if new_qty > 0:
                avg = (((qty * avg) + (mv.quantity * mv.rate)) / new_qty).quantize(Decimal("0.01"))
            stores[mv.store_id] = [new_qty, avg]
        else:
            if mv.quantity > qty:
                if apply:
                    raise _NegativeStock(mv)
                stores[mv.store_id] = [Decimal("0"), avg]
                last_avg = avg
                continue
            if apply:
                mv.rate = avg
                mv.amount = (mv.quantity * avg).quantize(Decimal("0.01"))
            stores[mv.store_id] = [qty - mv.quantity, avg]
        last_avg = stores[mv.store_id][1]
    total = sum((q for q, _ in stores.values()), Decimal("0"))
    # With nothing in stock anywhere the average stays what it last was, as it always has.
    weighted = (sum((q * a for q, a in stores.values()), Decimal("0")) / total).quantize(Decimal("0.01")) if total > 0 else last_avg
    return stores, total, weighted


def store_state(material_id=None) -> dict:
    """{material_id: {store_id: (quantity, average cost)}} for what each store holds, from the approved entries."""
    by_material = {}
    for mv in _approved_in_order(material_id):
        by_material.setdefault(mv.material_id, []).append(mv)
    return {mid: {sid: (qty, avg) for sid, (qty, avg) in _replay(moves)[0].items()} for mid, moves in by_material.items()}


def store_quantities(material_id=None) -> dict:
    """{material_id: {store_id: quantity}} - what each store holds."""
    return {mid: {sid: qty for sid, (qty, _) in held.items()} for mid, held in store_state(material_id).items()}


def stock_by_store(material, qty_map=None) -> dict:
    """{store_id: quantity} for one material. A material with no approved entry at all but a stock figure (set directly, not through an
    entry) is counted as the default store's."""
    held = (qty_map if qty_map is not None else store_quantities(material.id)).get(material.id)
    if not held and material.stock_qty:
        return {DEFAULT_STORE_ID: material.stock_qty}
    return dict(held or {})


def stock_at(material, store_id, qty_map=None) -> Decimal:
    """How much of this material one store holds."""
    return stock_by_store(material, qty_map).get(store_id or DEFAULT_STORE_ID, Decimal("0"))


def _material_dict(material, store_id=None, qty_map=None, state=None) -> dict:
    """Material.to_dict plus where the stock is: `store_stock` ({store id: quantity}). With a store picked, stock_qty / stock_value /
    pending_requested_qty are that store's own (the total across stores stays in `total_qty`)."""
    d = material.to_dict()
    if state is None:
        state = store_state(material.id)
    if qty_map is None:
        qty_map = {mid: {sid: qty for sid, (qty, _) in held.items()} for mid, held in state.items()}
    held = stock_by_store(material, qty_map)
    d["store_stock"] = {str(sid): float(q) for sid, q in held.items()}
    d["total_qty"] = d["stock_qty"]
    stores = state.get(material.id)
    if stores and not store_id:             # worth what each store's stock cost it - not the rounded blended average times the total
        d["stock_value"] = float(sum((q * a for q, a in stores.values()), Decimal("0")).quantize(Decimal("0.01")))
    if store_id:
        qty = held.get(store_id, Decimal("0"))
        avg = (stores or {}).get(store_id, (qty, material.avg_rate))[1]          # this store's own average cost
        d["stock_qty"] = float(qty)
        d["stock_value"] = float((qty * avg).quantize(Decimal("0.01")))
        d["pending_requested_qty"] = float(sum((mv.quantity for mv in material.movements
                                                if mv.kind == "out" and mv.status == "pending" and mv.store_id == store_id), start=Decimal("0")))
    return d


def _used_in_list(payload, f):
    """Which fire-protection system(s) a material is used in - any number of the fixed categories, plus
    whatever was typed for "Other - specify". Not a Fields.choice (that's one value, not several), so this
    is handled by hand and stored as JSON - see Material.used_in."""
    if "used_in" not in payload:
        return
    raw = payload.get("used_in")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        f.errors["used_in"] = "Choose from the list"
        return
    cleaned, seen = [], set()
    for item in raw:
        if not isinstance(item, str):
            continue
        item = item.strip()[:60]
        if not item or item.lower() in seen:
            continue
        seen.add(item.lower())
        cleaned.append(item)
    f.data["used_in"] = json.dumps(cleaned[:USED_IN_MAX_ITEMS])


def _material_fields(payload, required=False):
    f = Fields(payload)
    f.text("name", 120, required=required, label="the material's name")
    f.text("unit", 20)
    f.text("notes", 400)
    f.choice("frequency", FREQUENCY_CHOICES)
    _used_in_list(payload, f)
    if f.data.get("name"):
        dupe = Material.query.filter(db.func.lower(Material.name) == f.data["name"].lower())
        clash = dupe.first()
        if clash is not None and request.view_args.get("material_id") != clash.id:
            f.errors["name"] = "A material with that name already exists"
            f.data.pop("name", None)
    unit = f.data.get("unit")
    if unit and not MaterialUnit.query.filter(db.func.lower(MaterialUnit.name) == unit.lower()).first():
        db.session.add(MaterialUnit(name=unit))        # grow the picker's list - see MaterialUnit
    return f


def _supply_fields(payload, *, require_quantity, require_supplier=False, keep_payment=False, store_default=DEFAULT_STORE_ID):
    """Supply detail for a purchase - quantity, cost, who it was bought from, the bill and GST. Required
    together for an explicit stock-in; on Add material, a brand-new material's first purchase is optional,
    but once either quantity or rate is given, both are needed (so it's never stocked with a quantity but
    no cost, or vice versa). GST amount and total cost are always computed here, never trusted from the
    client - see _apply_stock_in.

    A manual stock-in is always on credit (kohal, 2026-11-04) - what was bought is owed to the supplier, so a
    supplier is required (require_supplier) and the payment fields are not read from the client at all. Cash
    purchases come in through an employee's approved material purchase instead (see cash_purchases.py).
    keep_payment is for editing one of those (or an older cash entry): its payment fields are left untouched."""
    f = Fields(payload)
    f.money("quantity", nullable=True)
    f.money("rate", nullable=True)
    f.date("entry_date")
    f.text("note", 200)
    f.text("bill_no", 60)
    f.money("gst_percent", nullable=True)
    store_field(payload, f, default=store_default)
    has_qty = f.data.get("quantity") is not None
    has_rate = f.data.get("rate") is not None
    wants_stock = has_qty or has_rate or require_quantity
    if wants_stock:
        if not has_qty:
            f.errors.setdefault("quantity", "Enter a quantity greater than 0")
        elif f.data["quantity"] <= 0:
            f.errors["quantity"] = "Enter a quantity greater than 0"
        if not has_rate:
            f.errors.setdefault("rate", "Enter a cost per unit")
    if f.data.get("gst_percent") is not None and f.data["gst_percent"] > 100:
        f.errors["gst_percent"] = "Enter a percentage from 0 to 100"
    if not keep_payment:
        f.data["payment_mode"] = "credit"
        f.data["payment_account"] = ""
    if not f.data.get("entry_date") and "entry_date" not in f.errors:
        f.data["entry_date"] = today_local()
    supplier_id = payload.get("supplier_id")
    if supplier_id not in (None, ""):
        supplier = db.session.get(Supplier, int(supplier_id)) if str(supplier_id).isdigit() else None
        if supplier is None:
            f.errors["supplier_id"] = "Pick a supplier"
        else:
            f.data["supplier_id"] = supplier.id
    if wants_stock and require_supplier and "supplier_id" not in f.data and "supplier_id" not in f.errors:
        f.errors["supplier_id"] = "Pick the supplier this credit purchase is with"
    return f, wants_stock


def _status_fields(approved):
    """status/approved_by/approved_at for a new movement - a stock-in is approved straight away if the
    person creating it is themselves someone who could approve it (auth.can_approve_stock_in), otherwise
    left pending for whoever can."""
    return dict(
        status="approved" if approved else "pending",
        approved_by_code=g.user.code if approved else None,
        approved_at=utcnow() if approved else None,
    )


def _apply_stock_in(material, data):
    """Create a stock-in movement. Stock itself (stock_qty/avg_rate) is never touched directly here - even
    when this request is approved on the spot, _recompute_material (called right after, by the caller) is
    the one source of truth for the blend, so an approved-later request goes through exactly the same math
    as one approved immediately."""
    qty, rate = data["quantity"], data["rate"]
    amount = qty * rate
    gst_percent = data.get("gst_percent") or Decimal("0")
    gst_amount = (amount * gst_percent / Decimal("100")).quantize(Decimal("0.01"))
    movement = MaterialMovement(
        material=material, kind="in", quantity=qty, rate=rate, amount=amount, store_id=data.get("store_id") or DEFAULT_STORE_ID,
        note=data.get("note", ""), entry_date=data["entry_date"], created_by_code=g.user.code,
        supplier_id=data.get("supplier_id"), bill_no=data.get("bill_no", ""),
        payment_mode=data.get("payment_mode", ""), payment_account=data.get("payment_account", ""), gst_percent=gst_percent, gst_amount=gst_amount,
        total_cost=amount + gst_amount,
        **_status_fields(can_approve_stock_in(g.user)),
    )
    db.session.add(movement)
    return movement


def _validate_given_by(payload, f, *, required=False):
    given_by_worker_id = payload.get("given_by_worker_id")
    if given_by_worker_id in (None, ""):
        if required:
            f.errors.setdefault("given_by_worker_id", "Pick who took the material")
        return
    worker = db.session.get(Worker, int(given_by_worker_id)) if str(given_by_worker_id).isdigit() else None
    if worker is None:
        f.errors["given_by_worker_id"] = "Pick who took the material"
    else:
        f.data["given_by_worker_id"] = worker.id


def _transport_fields(payload, f, *, required):
    """How the material got from the store to the project, and when (kohal, 2026-10-17) - required when
    approving a request, which is the only way material ever leaves the store now (kohal, 2026-10-19:
    "even issue to project should have the same process as material request" - the old direct-issue-from-
    Inventory shortcut, self-approved on the spot, is gone)."""
    mode = str(payload.get("transport_mode") or "").strip()[:40]
    if mode:
        f.data["transport_mode"] = mode
    elif required:
        f.errors.setdefault("transport_mode", "Choose how it was transported")
    raw = payload.get("transported_at")
    if raw not in (None, ""):
        try:
            f.data["transported_at"] = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            f.errors["transported_at"] = "Enter a valid date and time"
    elif required:
        f.data["transported_at"] = utcnow()


class _NegativeStock(Exception):
    """Raised mid-replay (see _recompute_material) - editing, deleting or backdating one entry can make
    another issue exceed what's actually left in stock at that point in the chronological order, even if
    the material's final stock_qty would still come out non-negative overall. Carries the movement that
    first went negative (kohal, 2026-10-19: "i want to implement a logic to take care of this" - after a
    real prod case where this had to be tracked down by hand) so the error can say exactly which date and
    entry to look at, not just "something's wrong somewhere"."""

    def __init__(self, movement):
        self.movement = movement
        super().__init__()


def _negative_stock_message(material, movement) -> str:
    """Names the actual entry and date that broke, not just that something did - the whole point of
    carrying it on the exception (see _NegativeStock's own docstring)."""
    kind_word = "stock-in" if movement.kind == "in" else "issue"
    where = f" for {movement.project.title}" if movement.kind == "out" and movement.project else ""
    unit = f" {material.unit}" if material.unit else ""
    return (f"Not enough {material.name} in stock{at_store(movement.store_id)} on {movement.entry_date.isoformat()} for that "
            f"{movement.quantity}{unit} {kind_word}{where} - check what's dated around then.")


def _recompute_material(material):
    """Rebuild stock_qty/avg_rate (and, since an issue draws down at whatever the average happened to be at
    the time, every issue's own rate/amount snapshot) from scratch by replaying every *approved* movement
    for this material in date order - a pending or rejected one (see MaterialMovement.status) never
    happened as far as stock is concerned, so it's skipped here, not just hidden in the UI. Needed after
    editing, deleting or approving any one entry - avg_rate is a running weighted average, so touching one
    entry can change every average calculated after it, not just that row.

    approved_at (then id) breaks a same-day tie, not id alone (kohal, 2026-10-22: "10 rods requested, 6 in
    stock... stock in 10 more... approve still shows not enough in stock") - a request can sit pending for
    a while with today's date already on it (id assigned back when it was first made), so once entry_date
    alone can't tell it apart from a stock-in recorded later that same day, id would otherwise replay the
    request first just because it's the older row, even though the stock-in it's waiting on was actually
    approved earlier today. approved_at is always set the moment a movement actually becomes approved (see
    _status_fields/approve_movement) - the one thing that actually reflects real approval order."""
    _stores, stock_qty, avg_rate = _replay(_approved_in_order(material.id), apply=True)
    material.stock_qty = stock_qty
    material.avg_rate = avg_rate


def _movement_fields(payload, *, needs_project):
    f = Fields(payload)
    f.money("quantity", nullable=False)
    f.date("entry_date")
    f.text("note", 200)
    store_field(payload, f, default=None)
    if needs_project:
        f.integer("project_id", low=1, high=999999999)
        if f.data.get("project_id") is None:
            if "project_id" not in f.errors:
                f.errors["project_id"] = "Pick a project"
        elif visible_projects().filter(Project.id == f.data["project_id"], Project.status != "completed").first() is None:
            f.errors["project_id"] = "Pick a project"
            f.data.pop("project_id", None)
    if f.data.get("quantity") is not None and f.data["quantity"] <= 0:
        f.errors["quantity"] = "Enter a quantity greater than 0"
    if not f.data.get("entry_date") and "entry_date" not in f.errors:
        f.data["entry_date"] = today_local()
    return f


@bp.get("/inventory")
def page():
    return render_template("inventory.html")


def _current_projects():
    """"Current projects" for the issue form's picker - not yet completed. visible_projects() already
    scopes this to what the signed-in person may see at all."""
    return visible_projects().filter(Project.status != "completed").order_by(Project.id.desc()).all()


def _suppliers_for_client():
    return [{"id": s.id, "name": s.name} for s in Supplier.query.order_by(Supplier.name).all()]


def _units_for_client():
    return [u.name for u in MaterialUnit.query.order_by(MaterialUnit.name).all()]


def _material_names():
    """Every material's name, for the Add/Edit material name field's autopredict - so a near-duplicate
    ("Cement" vs "cement bags") gets caught by typing, not just by the "already exists" error on save."""
    return [name for (name,) in db.session.query(Material.name).order_by(Material.name).all()]


def _workers_for_client():
    """Who can be picked as "Given by" on an issue - anyone on the Employee management list, not just
    sales (unlike Enquired by on leads), since it's whoever physically hands the material over."""
    return [{"id": w.id, "name": w.name} for w in Worker.query.order_by(Worker.name).all()]


def _store_filter():
    """The store the list is narrowed to (?store_id=), or None for every store together."""
    store_id = request.args.get("store_id", type=int)
    if store_id is not None and db.session.get(Store, store_id) is None:
        abort(422, "Pick a store from the list")
    return store_id


@bp.get("/api/inventory/materials")
def list_materials():
    store_id = _store_filter()
    materials = Material.query.order_by(Material.is_active.desc(), Material.name).all()
    state = store_state()
    qty_map = {mid: {sid: qty for sid, (qty, _) in held.items()} for mid, held in state.items()}
    rows = [_material_dict(m, store_id, qty_map, state) for m in materials]
    return jsonify(
        materials=rows,
        stores=stores_for_client(), store_id=store_id,
        projects=[{"id": p.id, "code": p.code, "title": p.title} for p in _current_projects()],
        suppliers=_suppliers_for_client(),
        payment_accounts=list(PAYMENT_ACCOUNTS),
        workers=_workers_for_client(),
        units=_units_for_client(),
        material_names=_material_names(),
        total_stock_value=round(sum(r["stock_value"] for r in rows), 2),
        currency=settings_for_client()["currency"],
        # For the Material requests / Restock tabs' own badges (kohal, 2026-10-17, restock 2026-10-21) -
        # cheap enough to just count here rather than make the list page wait on a second request only to
        # show a number on a tab.
        pending_request_count=MaterialMovement.query.filter_by(kind="out", status="pending").count(),
        restock_count=len(_restock_rows()),
        stock_in_request_count=_stock_in_pending().count(),
    )


@bp.post("/api/inventory/materials")
def add_material():
    payload = _payload()
    f = _material_fields(payload, required=True)
    sf, wants_stock = _supply_fields(payload, require_quantity=False, require_supplier=True)
    f.errors.update(sf.errors)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422
    material = Material(**f.data)
    db.session.add(material)
    movement = None
    if wants_stock:
        db.session.flush()         # stock_qty/avg_rate need their column defaults applied before recompute
        movement = _apply_stock_in(material, sf.data)
        db.session.flush()
        try:
            _check_cash_spend(movement)
        except _Overdrawn as exc:
            db.session.rollback()
            return jsonify(error=str(exc), fields={"amount": str(exc)}), 422
        if movement.status == "approved":
            _recompute_material(material)
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=movement.to_dict() if movement else None), 201


@bp.get("/api/inventory/materials/<int:material_id>")
def get_material(material_id):
    material = _material_or_404(material_id)
    return jsonify(
        material=_material_dict(material),
        stores=stores_for_client(),
        movements=[mv.to_dict() for mv in material.movements],
        projects=[{"id": p.id, "code": p.code, "title": p.title} for p in _current_projects()],
        suppliers=_suppliers_for_client(),
        payment_accounts=list(PAYMENT_ACCOUNTS),
        workers=_workers_for_client(),
        units=_units_for_client(),
        material_names=_material_names(),
        currency=settings_for_client()["currency"],
        can_approve_stock_in=can_approve_stock_in(g.user),
    )


SUPPLIER_DETAIL_FIELDS = ("contact_person", "phone", "email", "gstin", "address", "upi_id", "opening_balance")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
GSTIN = re.compile(r"^[0-9A-Z]{15}$")


def _supplier_fields(payload, *, create):
    """Name and details of a supplier, checked. Only what is sent is checked, so the same code serves create and edit;
    a name is needed to create one."""
    f = Fields(payload)
    if create or "name" in payload:
        f.text("name", 160, required=True, label="a supplier name")
    f.text("contact_person", 120)
    f.text("phone", 40)
    f.text("email", 160)
    f.text("gstin", 20)
    f.text("address", 400)
    f.text("upi_id", 80)
    f.money("opening_balance", nullable=True)
    if f.data.get("email") and not EMAIL.match(f.data["email"]):
        f.errors["email"] = "Enter an email like name@company.com"
    if "gstin" in f.data:
        f.data["gstin"] = f.data["gstin"].upper().replace(" ", "")
        if f.data["gstin"] and not GSTIN.match(f.data["gstin"]):
            f.errors["gstin"] = "A GST number is 15 letters and digits"
    if f.data.get("upi_id") and not UPI_ID.match(f.data["upi_id"]):
        f.errors["upi_id"] = "Enter a UPI ID like name@bank"
    if "opening_balance" in f.data and f.data["opening_balance"] is None:
        f.data["opening_balance"] = Decimal("0.00")
    name = f.data.get("name")
    if name and "name" not in f.errors:
        clash = Supplier.query.filter(db.func.lower(Supplier.name) == name.lower())
        if payload.get("_editing_id"):
            clash = clash.filter(Supplier.id != payload["_editing_id"])
        if clash.first():
            f.errors["name"] = "That supplier already exists"
    return f


@bp.post("/api/inventory/suppliers")
def add_supplier():
    """Add a supplier, same "add new on the fly" pattern as Role (see app/roles.py) - just a name from a stock-in or a
    purchase form. With details or a starting balance (kohal, 2026-11-05) it is the admin's own form on the Suppliers page."""
    payload = _payload()
    detailed = any(str(payload.get(k) or "").strip() not in ("", "0") for k in SUPPLIER_DETAIL_FIELDS)
    if detailed and not g.user.is_admin:
        abort(403, "Only the admin can set a supplier's details or starting balance.")
    f = _supplier_fields(payload, create=True)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422
    supplier = Supplier(**f.data)
    db.session.add(supplier)
    db.session.commit()
    return jsonify(supplier={"id": supplier.id, "name": supplier.name}), 201


def _phone_digits(text):
    return re.sub(r"\D", "", text or "")


@bp.get("/api/inventory/suppliers/match")
def match_supplier():
    """The supplier already on file with this contact number, if any (kohal, 2026-12-13: Admin purchase's "add supplier" - "if the contact
    number is same, assign the same supplier"). Numbers are compared by their digits, the last 10 (so +91 98765 43210 and 9876543210 are one
    number). Phones are stored encrypted, so this reads them in Python rather than asking the database."""
    wanted = _phone_digits(request.args.get("phone"))[-10:]
    if len(wanted) < 10:
        return jsonify(supplier=None)
    for s in Supplier.query.order_by(Supplier.id).all():
        have = _phone_digits(s.phone)
        if len(have) >= 10 and have[-10:] == wanted:
            return jsonify(supplier={"id": s.id, "name": s.name})
    return jsonify(supplier=None)


@bp.patch("/api/inventory/suppliers/<int:supplier_id>")
def update_supplier(supplier_id):
    """Fill in or correct a supplier's details and starting balance - the admin's alone."""
    if not g.user.is_admin:
        abort(403, "Only the admin can change a supplier's details.")
    supplier = db.session.get(Supplier, supplier_id)
    if supplier is None:
        abort(404)
    payload = dict(_payload(), _editing_id=supplier.id)
    f = _supplier_fields(payload, create=False)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422
    for key, value in f.data.items():
        setattr(supplier, key, value)
    db.session.commit()
    return jsonify(**_supplier_detail(supplier))


# ---------- Suppliers: what is owed on credit purchases (kohal, 2026-11-04) ----------
#
# Every manual stock-in is on credit, so a supplier's credit is simply the total cost (GST included) of the
# approved credit stock-ins naming them. Opened from the Suppliers tile on the Me tab.

def _credit_rows(supplier_id=None):
    q = MaterialMovement.query.filter_by(kind="in", status="approved", payment_mode="credit")
    q = q.filter(MaterialMovement.supplier_id == supplier_id) if supplier_id else q.filter(MaterialMovement.supplier_id.isnot(None))
    return q.order_by(MaterialMovement.entry_date.desc(), MaterialMovement.id.desc()).all()


@bp.get("/suppliers")
def suppliers_page():
    return render_template("suppliers.html")


SUPPLIER_PAY_MODES = ("Cash", "UPI", "Bank transfer", "Cheque")
UPI_ID = re.compile(r"^[A-Za-z0-9._\-]{2,64}@[A-Za-z][A-Za-z0-9]{1,30}$")


def _owed(supplier):
    """(starting balance, credit bought since, paid so far) for one supplier - what is still owed is the first two
    added up, less the third."""
    bought = sum((mv.total_cost for mv in _credit_rows(supplier.id)), Decimal("0"))
    paid = sum((p.amount for p in SupplierPayment.query.filter_by(supplier_id=supplier.id).all()), Decimal("0"))
    return supplier.opening_balance or Decimal("0"), bought, paid


@bp.get("/api/inventory/suppliers/credit")
def supplier_credit_list():
    bought, count = {}, {}
    for mv in _credit_rows():
        bought[mv.supplier_id] = bought.get(mv.supplier_id, Decimal("0")) + mv.total_cost
        count[mv.supplier_id] = count.get(mv.supplier_id, 0) + 1
    paid = {}
    for p in SupplierPayment.query.all():
        paid[p.supplier_id] = paid.get(p.supplier_id, Decimal("0")) + p.amount
    rows = []
    for s in Supplier.query.order_by(Supplier.name).all():
        owed = (s.opening_balance or 0) + bought.get(s.id, 0) - paid.get(s.id, 0)
        # Paid more than was owed = an advance given to the supplier (kohal, 2026-11-21): shown beside, not netted against, what other suppliers are owed.
        rows.append({"id": s.id, "name": s.name, "credit": float(max(owed, 0)), "advance": float(max(-owed, 0)),
                     "purchases": count.get(s.id, 0), "starting": float(s.opening_balance or 0)})
    rows.sort(key=lambda r: (-r["credit"], -r["advance"], r["name"].lower()))
    return jsonify(suppliers=rows, total=round(sum(r["credit"] for r in rows), 2), total_advance=round(sum(r["advance"] for r in rows), 2),
                   can_edit=g.user.is_admin, currency=settings_for_client()["currency"])


def _supplier_has_history(supplier_id):
    """Anything at all on record for this supplier - a stock-in of any status or a payment. Deleting one that has
    history would blank the supplier off those stock-ins and drop its payments from the Accounts page."""
    supplier = db.session.get(Supplier, supplier_id)
    return (MaterialMovement.query.filter_by(supplier_id=supplier_id).first() is not None
            or SupplierPayment.query.filter_by(supplier_id=supplier_id).first() is not None
            or bool(supplier and supplier.opening_balance))


def _supplier_detail(supplier):
    rows = _credit_rows(supplier.id)
    opening, bought, paid = _owed(supplier)
    payments = (SupplierPayment.query.filter_by(supplier_id=supplier.id)
                .order_by(SupplierPayment.entry_date.desc(), SupplierPayment.id.desc()).all())
    owed = opening + bought - paid
    return dict(
        # credit: what is due to them; advance: what they hold in advance (paid above what was due) - it is set off against the next credit purchases.
        name=supplier.name, credit=float(max(owed, 0)), advance=float(max(-owed, 0)), starting=float(opening), bought=float(bought), paid=float(paid),
        phone=supplier.phone or "", upi_id=supplier.upi_id or "", contact_person=supplier.contact_person or "",
        email=supplier.email or "", gstin=supplier.gstin or "", address=supplier.address or "",
        can_pay=g.user.is_admin, can_edit=g.user.is_admin,
        can_delete=g.user.is_admin and not _supplier_has_history(supplier.id),
        entries=[{"id": mv.id, "material_id": mv.material_id, "material_name": mv.material.name, "unit": mv.material.unit,
                  "quantity": float(mv.quantity), "bill_no": mv.bill_no, "note": mv.note,
                  "entry_date": mv.entry_date.isoformat(), "total_cost": float(mv.total_cost)} for mv in rows],
        payments=[p.to_dict() for p in payments],
        payment_accounts=list(PAYMENT_ACCOUNTS), pay_modes=list(SUPPLIER_PAY_MODES),
        currency=settings_for_client()["currency"])


@bp.get("/api/inventory/suppliers/<int:supplier_id>/credit")
def supplier_credit_detail(supplier_id):
    supplier = db.session.get(Supplier, supplier_id)
    if supplier is None:
        abort(404)
    return jsonify(**_supplier_detail(supplier))


@bp.delete("/api/inventory/suppliers/<int:supplier_id>")
def delete_supplier(supplier_id):
    """Remove a supplier (kohal, 2026-11-04) - the admin's alone, and only one nothing has been bought from or paid:
    a supplier with stock-ins or payments on record stays, so what is owed and what was paid is never lost."""
    if not g.user.is_admin:
        abort(403, "Only the admin can delete a supplier.")
    supplier = db.session.get(Supplier, supplier_id)
    if supplier is None:
        abort(404)
    if _supplier_has_history(supplier.id):
        abort(409, "This supplier has purchases or payments on record, so it can't be deleted.")
    db.session.delete(supplier)
    db.session.commit()
    return jsonify(ok=True)


@bp.post("/api/inventory/suppliers/<int:supplier_id>/payments")
def pay_supplier(supplier_id):
    """Pay a supplier part or all of what is owed (kohal, 2026-11-04) - the admin's alone, since it goes out through
    the bank accounts. The contact number and UPI ID shown on the form are saved on the supplier if changed.
    What is due is the usual most to pay, but the admin may pay more (kohal, 2026-11-21): the part above what is due is an advance given to the supplier,
    shown on the Suppliers tab and set off by their next credit purchases. Because it can be a slip of the finger, going above what is due is only done when
    the request says `confirm_advance: true` - otherwise it is refused with the figures, for the page to ask."""
    if not g.user.is_admin:
        abort(403, "Only the admin can pay a supplier - it is paid out through the bank accounts.")
    supplier = db.session.get(Supplier, supplier_id)
    if supplier is None:
        abort(404)
    payload = _payload()
    f = Fields(payload)
    f.money("amount", nullable=False)
    f.date("entry_date")
    f.text("note", 200)
    f.text("phone", 40)
    f.text("upi_id", 80)
    f.choice("payment_account", PAYMENT_ACCOUNTS)
    f.choice("mode", SUPPLIER_PAY_MODES)
    errors = f.errors
    for key, msg in (("payment_account", "Choose the account it is paid from"), ("mode", "Choose how it is paid")):
        if key not in f.data and key not in errors:
            errors[key] = msg
    opening, bought, paid = _owed(supplier)
    due = max(opening + bought - paid, Decimal("0"))
    amount = f.data.get("amount")
    advance_added = Decimal("0")
    if "amount" not in errors:
        if amount is None or amount <= 0:
            errors["amount"] = "Enter an amount greater than 0"
        elif amount > due:
            advance_added = (amount - due).quantize(Decimal("0.01"))
            if payload.get("confirm_advance") is not True:
                cur = settings_for_client()["currency"]
                shown = f"{due:,.2f}".rstrip("0").rstrip(".")
                extra = f"{advance_added:,.2f}".rstrip("0").rstrip(".")
                errors["amount"] = (f"Only {cur}{shown} is due to this supplier - {cur}{extra} of this would be an advance" if due > 0
                                    else f"Nothing is due to this supplier - {cur}{extra} of this would be an advance")
    upi = f.data.get("upi_id") or ""
    if upi and not UPI_ID.match(upi):
        errors["upi_id"] = "Enter a UPI ID like name@bank"
    if not errors and (short := spend_error(f.data["payment_account"], amount, f.data.get("entry_date"))):
        errors["amount"] = short
    if errors:
        return jsonify(error="Check the highlighted fields", fields=errors), 422
    supplier.phone = f.data.get("phone", "")
    supplier.upi_id = upi
    payment = SupplierPayment(supplier=supplier, amount=amount.quantize(Decimal("0.01")), payment_account=f.data["payment_account"],
                              mode=f.data["mode"], note=f.data.get("note", ""), entry_date=f.data.get("entry_date") or today_local(),
                              created_by_code=g.user.code)
    db.session.add(payment)
    db.session.commit()
    return jsonify(payment=payment.to_dict(), advance_added=float(advance_added), **_supplier_detail(supplier)), 201


@bp.patch("/api/inventory/materials/<int:material_id>")
def update_material(material_id):
    material = _material_or_404(material_id)
    payload = _payload()
    f = _material_fields(payload)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422
    for key, value in f.data.items():
        setattr(material, key, value)
    if "is_active" in payload:
        material.is_active = bool(payload["is_active"])
    db.session.commit()
    return jsonify(material=_material_dict(material))


@bp.post("/api/inventory/materials/<int:material_id>/stock-in")
def stock_in(material_id):
    material = _material_or_404(material_id)
    f, _ = _supply_fields(_payload(), require_quantity=True, require_supplier=True)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422
    movement = _apply_stock_in(material, f.data)
    db.session.flush()
    try:
        _check_cash_spend(movement)
    except _Overdrawn as exc:
        db.session.rollback()
        return jsonify(error=str(exc), fields={"amount": str(exc)}), 422
    if movement.status == "approved":
        try:
            _recompute_material(material)
        except _NegativeStock as exc:
            msg = _negative_stock_message(material, exc.movement)
            db.session.rollback()
            return jsonify(error=msg), 422
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=movement.to_dict()), 201


@bp.post("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>/bill")
def upload_bill(material_id, movement_id):
    """The purchase's receipt or invoice - attached after the fact (it isn't always to hand when the
    stock-in itself is logged), and only for a stock-in, since an issue has no bill of its own."""
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    if movement.kind != "in":
        abort(422, "Only a stock-in entry can have a bill.")
    files = request.files.getlist("bill")
    if not files:
        abort(422, "Choose a file")
    try:
        filename = save_upload(files[0], "materials", allowed=DOCUMENT_TYPES)
    except UploadError as err:
        abort(422, err.message)
    if movement.bill_filename:
        delete_upload("materials", movement.bill_filename)
    movement.bill_filename = filename
    db.session.commit()
    return jsonify(movement=movement.to_dict()), 201


@bp.delete("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>/bill")
def delete_bill(material_id, movement_id):
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    if movement.bill_filename:
        delete_upload("materials", movement.bill_filename)
        movement.bill_filename = None
        db.session.commit()
    return jsonify(movement=movement.to_dict())


@bp.patch("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>")
def update_movement(material_id, movement_id):
    """Fix a bulk-entry mistake on an already-saved stock-in or issue - quantity and (for a stock-in) cost
    are the usual culprits, but everything on the entry can be corrected. stock_qty/avg_rate (and every
    later issue's own rate snapshot) are rebuilt from scratch afterwards - see _recompute_material."""
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    payload = _payload()
    if movement.kind == "in":
        keep_payment = movement.payment_mode == "cash"      # an employee's cash purchase stays cash
        f, _ = _supply_fields(payload, require_quantity=True, keep_payment=keep_payment, store_default=None)
        if f.errors:
            return jsonify(error="Check the highlighted fields", fields=f.errors), 422
        amount = f.data["quantity"] * f.data["rate"]
        gst_percent = f.data.get("gst_percent") or Decimal("0")
        gst_amount = (amount * gst_percent / Decimal("100")).quantize(Decimal("0.01"))
        movement.quantity = f.data["quantity"]
        movement.rate = f.data["rate"]
        movement.amount = amount
        movement.store_id = f.data.get("store_id") or movement.store_id
        movement.entry_date = f.data["entry_date"]
        movement.note = f.data.get("note", "")
        movement.supplier_id = f.data.get("supplier_id")
        movement.bill_no = f.data.get("bill_no", "")
        if not keep_payment:
            movement.payment_mode = f.data["payment_mode"]
            movement.payment_account = f.data["payment_account"]
        movement.gst_percent = gst_percent
        movement.gst_amount = gst_amount
        movement.total_cost = amount + gst_amount
    else:
        f = _movement_fields(payload, needs_project=True)
        _validate_given_by(payload, f)
        if f.errors:
            return jsonify(error="Check the highlighted fields", fields=f.errors), 422
        movement.quantity = f.data["quantity"]
        movement.store_id = f.data.get("store_id") or movement.store_id
        movement.project_id = f.data["project_id"]
        movement.entry_date = f.data["entry_date"]
        movement.note = f.data.get("note", "")
        movement.given_by_worker_id = f.data.get("given_by_worker_id")
    try:
        _check_cash_spend(movement)
    except _Overdrawn as exc:
        db.session.rollback()
        return jsonify(error=str(exc), fields={"amount": str(exc)}), 422
    try:
        _recompute_material(material)
    except _NegativeStock as exc:
        msg = _negative_stock_message(material, exc.movement)
        db.session.rollback()
        return jsonify(error=msg), 422
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=movement.to_dict())


class _Overdrawn(Exception):
    """A stock-in bought for cash would take its account below zero (see accounts.spend_error)."""


def _check_cash_spend(movement):
    """Raise _Overdrawn when an approved cash stock-in pays more than its account holds (kohal, 2026-12-11: "bank can never go in negative
    balance"). Called once the movement is saved and flushed, so it is already part of the balance - spend_error adds it back."""
    if movement.kind != "in" or movement.status != "approved" or movement.payment_mode != "cash":
        return
    db.session.flush()
    short = spend_error(movement.payment_account, movement.total_cost or movement.amount, movement.entry_date, counted=True)
    if short:
        raise _Overdrawn(short)


def approve_movement(movement, approver):
    """Approve a pending movement (see MaterialMovement.status) - the caller has already checked the
    approver is allowed to (can_approve_stock_in for a stock-in; for an issue, anyone with Inventory access
    except whoever requested it - see approve_material_request)."""
    movement.status = "approved"
    movement.approved_by_code = approver.code
    movement.approved_at = utcnow()
    _check_cash_spend(movement)
    _recompute_material(movement.material)


def reject_movement(movement, approver):
    """Reject a pending movement - permanent, same as a deleted one, but the row (and who turned it down)
    stays on record instead of disappearing."""
    movement.status = "rejected"
    movement.approved_by_code = approver.code
    movement.approved_at = utcnow()


def _pending_or_409(movement):
    if movement.status != "pending":
        abort(409, "This entry isn't waiting for approval.")


@bp.post("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>/approve")
def approve_stock_in(material_id, movement_id):
    """Only a stock-in goes through here - an issue request is approved from the Material requests tab
    below (approve_material_request), which also records who took the material out and how."""
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    if movement.kind != "in":
        abort(422, "Approve an issue from its project instead.")
    _pending_or_409(movement)
    if not can_approve_stock_in(g.user):
        abort(403, "Only an accountant or office assistant can approve a stock-in.")
    try:
        approve_movement(movement, g.user)
    except _Overdrawn as exc:
        db.session.rollback()
        return jsonify(error=str(exc)), 422
    except _NegativeStock as exc:
        msg = _negative_stock_message(material, exc.movement)
        db.session.rollback()
        return jsonify(error=msg), 422
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=movement.to_dict())


@bp.post("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>/reject")
def reject_stock_in(material_id, movement_id):
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    if movement.kind != "in":
        abort(422, "Reject an issue request from the Material requests tab instead.")
    _pending_or_409(movement)
    if not can_approve_stock_in(g.user):
        abort(403, "Only an accountant or office assistant can reject a stock-in.")
    reject_movement(movement, g.user)
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=movement.to_dict())


# ---------- Material requests (kohal, 2026-10-17, updated 2026-10-19, 2026-10-20) ----------
#
# Every pending request, gathered from every project, in one place - an issue ('out') to a project, or a
# return ('in') from one back to stock (kohal, 2026-10-20: "there should be a return to inventory request
# as well"). "Anyone with Inventory access can approve", so this needs nothing beyond the blueprint's own
# check_module("inventory") gate above, except whoever asked for it in the first place (kohal, 2026-10-19:
# "creator user cannot be approval" - no self-approval, not even for an admin's own request, and the same
# ban applies to rejecting it, kohal 2026-10-20 - deciding your own request either way is still deciding
# it); approving records who physically handled the material, how, and when. Asking to issue more than what's in stock
# approves only what's there and splits the rest into a new pending request for the same project, which
# surfaces here again once there's enough stock - a return has no such ceiling (adding stock back can't run
# out), so approving less than claimed just corrects the quantity down instead.

def _material_request_dict(movement):
    d = movement.to_dict()
    d["material_name"] = movement.material.name
    d["material_code"] = movement.material.code
    d["unit"] = movement.material.unit
    held = stock_by_store(movement.material)
    d["stock_qty"] = float(held.get(movement.store_id, Decimal("0")))              # what the request's own store holds
    d["store_stock"] = {str(sid): float(q) for sid, q in held.items()}             # and what each store does, for an approver who hands it out of another
    return d


@bp.get("/api/inventory/material-requests")
def material_requests():
    # requested=True only (kohal, 2026-10-19) - a direct issue from Inventory itself is never pending
    # anyway (see MaterialMovement's own docstring), so this filter changes nothing here in practice; it's
    # here for the same reason material_request_history below actually needs it. Both kinds (kohal,
    # 2026-10-20) - an issue request and a return request sit in the same queue, told apart by `kind` in
    # what's returned.
    pending = (MaterialMovement.query.filter(MaterialMovement.kind.in_(("out", "in")),
                                              MaterialMovement.status == "pending", MaterialMovement.requested.is_(True))
               .order_by(MaterialMovement.created_at).all())
    return jsonify(
        requests=[_material_request_dict(mv) for mv in pending],
        stores=stores_for_client(),
        workers=_workers_for_client(),
        transport_modes=list(TRANSPORT_MODES),
        restock_count=len(_restock_rows()),
        stock_in_request_count=_stock_in_pending().count(),
    )


# ---------- Stock-in requests (kohal, 2026-11-04) ----------
#
# A stock-in raised by someone who can't approve one themselves (a project manager, say) waits as a pending
# stock-in (see _status_fields). This tab is where those are raised from and seen: pending ones for an accountant,
# office assistant or the admin to approve or reject, and the ones already dealt with. Approving and rejecting use
# the same per-material routes as always (approve_stock_in / reject_stock_in).

def _stock_in_pending():
    return MaterialMovement.query.filter(MaterialMovement.kind == "in", MaterialMovement.status == "pending",
                                         MaterialMovement.requested.is_(False))


@bp.get("/api/inventory/stock-in-requests")
def stock_in_requests():
    pending = _stock_in_pending().order_by(MaterialMovement.created_at).all()
    history = (MaterialMovement.query
               .filter(MaterialMovement.kind == "in", MaterialMovement.status.in_(("approved", "rejected")),
                       MaterialMovement.requested.is_(False), MaterialMovement.approved_by_code.isnot(None),
                       MaterialMovement.approved_by_code != MaterialMovement.created_by_code)
               .order_by(MaterialMovement.approved_at.desc(), MaterialMovement.id.desc()).limit(100).all())
    return jsonify(
        requests=[_material_request_dict(mv) for mv in pending],
        stores=stores_for_client(),
        history=[_material_request_dict(mv) for mv in history],
        materials=[{"id": m.id, "name": m.name, "unit": m.unit} for m in Material.query.filter_by(is_active=True).order_by(Material.name)],
        can_approve=can_approve_stock_in(g.user), currency=settings_for_client()["currency"],
        restock_count=len(_restock_rows()), pending_request_count=MaterialMovement.query.filter_by(kind="out", status="pending").count(),
    )


@bp.get("/api/inventory/material-requests/history")
def material_request_history():
    """Every request that's been dealt with, newest first - who asked, who approved or rejected it, and
    when (kohal, 2026-10-19: "we need to show material request history as well along with who approved
    it"), same section of the Material requests tab as the pending list above. requested=True only (kohal,
    2026-10-19: "requetor and creator are the same still somehow") - a direct issue from Inventory itself is
    always self-approved by design (see MaterialMovement's own docstring), which looked exactly like a
    self-approved *request* once both showed up in the same list, right after self-approval had just been
    turned off for requests specifically. A direct issue still shows - in the material's own movement
    history - just not here, since it was never a request in the first place."""
    rows = (MaterialMovement.query
            .filter(MaterialMovement.kind.in_(("out", "in")), MaterialMovement.status != "pending",
                    MaterialMovement.requested.is_(True))
            .order_by(MaterialMovement.approved_at.desc(), MaterialMovement.created_at.desc())
            .limit(200).all())
    return jsonify(requests=[_material_request_dict(mv) for mv in rows])


# ---------- Restock (kohal, 2026-10-21) ----------
#
# "if the requested material quantity or the material itself is not available in the inventory then in
# inventory (in a new subtab called restock) there should be an entry created saying this material and min
# this much quantity needs to be restocked - required in this project" - every pending issue request that
# current stock can't fully cover right now, grouped by material, so whoever buys stock has one list of
# exactly what's short and which project(s) are waiting on it. Computed fresh from the same pending queue
# Material requests already shows, never stored - a material already fully covered by stock never appears
# here even while its request is still waiting on someone to approve it; only an actual shortage does.

def _restock_rows():
    pending = (MaterialMovement.query
               .filter_by(kind="out", status="pending", requested=True)
               .order_by(MaterialMovement.created_at).all())
    # One list per material *and store* - what Dhanbad is short of is not covered by what Nagpur holds.
    by_material = {}
    for mv in pending:
        by_material.setdefault((mv.material_id, mv.store_id), []).append(mv)
    qty_map = store_quantities()

    rows = []
    for (material_id, store_id), movements in by_material.items():
        material = movements[0].material
        total_requested = sum((mv.quantity for mv in movements), start=Decimal("0"))
        held = stock_at(material, store_id, qty_map)
        shortfall = total_requested - held
        if shortfall <= 0:
            continue
        by_project = {}
        for mv in movements:
            entry = by_project.setdefault(mv.project_id, {
                "project_id": mv.project_id,
                "project_code": mv.project.code if mv.project else None,
                "project_title": mv.project.title if mv.project else None,
                "quantity": Decimal("0"),
            })
            entry["quantity"] += mv.quantity
        projects = sorted(by_project.values(), key=lambda p: p["project_title"] or "")
        rows.append({
            "material_id": material.id, "material_code": material.code, "material_name": material.name,
            "store_id": store_id, "store_name": store_name(store_id),
            "unit": material.unit, "stock_qty": float(held),
            "requested_qty": float(total_requested), "restock_qty": float(shortfall),
            "projects": [{**p, "quantity": float(p["quantity"])} for p in projects],
        })
    rows.sort(key=lambda r: (r["material_name"].lower(), r["store_id"]))
    return rows


@bp.get("/api/inventory/restock")
def restock():
    return jsonify(
        restock=_restock_rows(), stores=stores_for_client(),
        pending_request_count=MaterialMovement.query.filter_by(kind="out", status="pending").count(),
        stock_in_request_count=_stock_in_pending().count(),
    )


@bp.post("/api/inventory/material-requests/<int:movement_id>/approve")
def approve_material_request(movement_id):
    movement = MaterialMovement.query.filter(MaterialMovement.id == movement_id,
                                              MaterialMovement.kind.in_(("out", "in"))).first()
    if movement is None:
        abort(404)
    _pending_or_409(movement)
    if movement.created_by_code == g.user.code and not g.user.is_admin:     # an admin may approve their own (kohal, 2026-11-02)
        abort(403, "Someone else needs to approve this - not whoever asked for it.")
    material = movement.material
    requested = movement.quantity
    payload = _payload()
    is_return = movement.kind == "in"

    f = Fields(payload)
    f.money("quantity", nullable=False)
    # The approver can hand it out of (or take it back into) a different store than the one asked for - material is often in another store.
    store_field(payload, f, default=movement.store_id)
    store_id = f.data.get("store_id") or movement.store_id
    held = stock_at(material, store_id)
    qty = f.data.get("quantity")
    if qty is None:
        f.errors.setdefault("quantity", "Enter a quantity greater than 0")
    elif qty <= 0:
        f.errors["quantity"] = "Enter a quantity greater than 0"
    elif qty > requested:
        f.errors["quantity"] = f"Only {requested} {material.unit or ''} was requested".strip()
    elif not is_return and qty > held:
        f.errors["quantity"] = f"Only {held} {material.unit or 'in'} stock{at_store(store_id)}"
    _validate_given_by(payload, f, required=True)
    _transport_fields(payload, f, required=True)
    if f.errors:
        return jsonify(error="Check the highlighted fields", fields=f.errors), 422

    movement.quantity = qty
    movement.store_id = store_id
    # _recompute_material replays every approved movement for this material in (entry_date, id) order to
    # work out whether stock ever went negative - but entry_date on a pending request is still whatever
    # date it was first *asked for* (request_material, app/projects.py, sets it to that day), never moved
    # to reflect when it's actually approved and handed over. Left alone, an old request approved today
    # replays *before* a stock-in recorded with a later entry_date in the meantime, even though the stock
    # from that stock-in is sitting right there - producing a false "not enough in stock" the moment it's
    # approved (kohal, 2026-10-22: "10 rods requested, 6 in stock... stock in 10 more... approve still
    # shows not enough in stock"). transported_at (already validated above, assigned to the row below) is
    # exactly "when this actually left the store" - entry_date needs to track it for the replay to reason
    # about this correctly. transported_at is stored naive-UTC (utcnow()'s own convention) - entry_date
    # has to go through to_local() first, same as today_local() everywhere else entry_date is set, or the
    # UTC/local day boundary (here, IST is UTC+5:30) can put it a calendar day off from what was actually
    # a same-day stock-in, reproducing the exact bug this line was meant to fix.
    movement.entry_date = to_local(f.data["transported_at"]).date()
    if is_return:
        # _recompute_material only re-stamps rate/amount for an issue ('out') during its replay - an 'in'
        # row's amount is never touched there, so approving a smaller quantity than claimed has to be
        # reflected here or it would silently overstate what came back.
        movement.amount = (qty * movement.rate).quantize(Decimal("0.01"))
    movement.given_by_worker_id = f.data.get("given_by_worker_id")
    movement.transport_mode = f.data.get("transport_mode", "")
    movement.transported_at = f.data.get("transported_at")
    remainder = None
    if not is_return:
        shortfall = requested - qty
        if shortfall > 0:
            # The part that couldn't be covered stays as its own pending request against the same project,
            # so it's still there - and still flagged (see Material.pending_requested_qty) - once more
            # stock comes in, instead of silently losing track of what was short. A return has no such
            # shortfall to carry forward - approving less than claimed just means less actually came back,
            # not that the project is still owed anything.
            remainder = MaterialMovement(
                material=material, kind="out", quantity=shortfall, rate=movement.rate, amount=shortfall * movement.rate,
                project_id=movement.project_id, note=movement.note, entry_date=movement.entry_date, store_id=store_id,
                created_by_code=movement.created_by_code, status="pending", requested=True,
            )
            db.session.add(remainder)
    try:
        approve_movement(movement, g.user)
    except _NegativeStock as exc:
        msg = _negative_stock_message(material, exc.movement)
        db.session.rollback()
        return jsonify(error=msg), 422
    db.session.commit()
    return jsonify(material=_material_dict(material), movement=_material_request_dict(movement),
                    remainder=_material_request_dict(remainder) if remainder else None)


@bp.post("/api/inventory/material-requests/<int:movement_id>/reject")
def reject_material_request(movement_id):
    movement = MaterialMovement.query.filter(MaterialMovement.id == movement_id,
                                              MaterialMovement.kind.in_(("out", "in"))).first()
    if movement is None:
        abort(404)
    _pending_or_409(movement)
    if movement.created_by_code == g.user.code and not g.user.is_admin:
        abort(403, "Someone else needs to decide this - not whoever asked for it.")
    reject_movement(movement, g.user)
    db.session.commit()
    return jsonify(movement=_material_request_dict(movement))


@bp.delete("/api/inventory/materials/<int:material_id>/movements/<int:movement_id>")
def delete_movement(material_id, movement_id):
    """Remove a bulk-entry mistake entirely, same recompute as update_movement above."""
    material = _material_or_404(material_id)
    movement = _movement_or_404(material, movement_id)
    bill_filename = movement.bill_filename
    db.session.delete(movement)
    try:
        _recompute_material(material)
    except _NegativeStock as exc:
        msg = _negative_stock_message(material, exc.movement)
        db.session.rollback()
        return jsonify(error=msg), 422
    db.session.commit()
    if bill_filename:          # only delete the actual file once the row's gone for good, not before
        delete_upload("materials", bill_filename)
    return jsonify(material=_material_dict(material))
