"""Bills on a project (kohal, 2026-12-20: "for running projects there are general cases where an RA bill is sent to get some amount of money and
material billed ... a subtab of Billing in each project").

A bill is raised from the project's Bills & payment tab by the admin or the accountant (auth.can_manage_bills): number, date, RA or final, the
PO, the party (picked from the project's client), and one line - particulars, unit, quantity, amount, GST. It is open until money is recorded
against it. Only the admin records what was received (it counts as money in on the Accounts page): which part of the bill's amount it pays
(a % of the base amount), the GST on that part, the TDS the client held back, and what actually reached which account, when and how. A bill
settled in parts shows each receipt and what is still left to receive.

Nothing here touches the project's own payment schedule (ProjectPayment) or its "Remaining" figure."""

from decimal import ROUND_HALF_UP, Decimal

from flask import Blueprint, abort, g, jsonify, request

from .auth import can_manage_bills
from .constants import BILL_RECEIPT_MODES, BILL_TYPES, PAYMENT_ACCOUNTS
from .extensions import db
from .models import ProjectBill, ProjectBillCreditNote, ProjectBillPayment
from .modules import check_module
from .projects import _project_or_404
from .timeutil import today_local
from .uploads import DOCUMENT_TYPES, UploadError, delete_upload, save_upload
from .validation import Fields, api_errors, parse_money

bp = Blueprint("billing", __name__)
api_errors(bp)

TYPE_LABELS = dict(BILL_TYPES)
CENT = Decimal("0.01")
SNAP = Decimal("0.05")          # a receipt this close to everything that was left is taken as paying all of it (no 3-paise "open" bills)


@bp.before_request
def _billing_access():
    check_module("projects")
    if not can_manage_bills(g.user):
        abort(403, "Only the admin or the accountant can see bills.")


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _percent(raw, errors, name, low=Decimal(0), high=Decimal(100), blank=Decimal(0)):
    if raw in (None, ""):
        return blank
    try:
        value = Decimal(str(raw))
        if not value.is_finite() or value < low or value > high:
            raise ValueError
        return value
    except (ValueError, ArithmeticError):
        errors[name] = f"Enter a percentage from {low} to {high}"
        return None


def _settled(bill) -> Decimal:
    """How much of the bill's total the receipts so far pay off: their base amount and GST (the TDS is part of what they settle)."""
    return sum((p.base_amount + p.gst_amount for p in bill.payments), Decimal(0))


def _payment_dict(p):
    return {
        "id": p.id, "paid_date": p.paid_date.isoformat(), "base_percent": float(p.base_percent), "base_amount": float(p.base_amount),
        "gst_percent": float(p.gst_percent), "gst_amount": float(p.gst_amount), "tds_percent": float(p.tds_percent),
        "tds_amount": float(p.tds_amount), "amount_received": float(p.amount_received), "payment_account": p.payment_account, "mode": p.mode,
        "recorded_by": p.created_by.name if p.created_by else None,
    }


def _credit_note_dict(n):
    return {
        "id": n.id, "credit_note_no": n.credit_note_no, "credit_note_date": n.credit_note_date.isoformat(), "amount": float(n.amount),
        "payment_account": n.payment_account, "mode": n.mode, "file_url": f"/uploads/project_credit_notes/{n.filename}" if n.filename else None,
        "recorded_by": n.created_by.name if n.created_by else None,
    }


def bill_dict(bill) -> dict:
    base_left = bill.amount - sum((p.base_amount for p in bill.payments), Decimal(0))
    remaining = max(bill.total_amount - _settled(bill), Decimal(0))
    paid = base_left <= 0
    return {
        "id": bill.id, "bill_no": bill.bill_no, "bill_date": bill.bill_date.isoformat(), "bill_type": bill.bill_type,
        "type_label": TYPE_LABELS.get(bill.bill_type, "Bill"), "po_no": bill.po_no, "po_date": bill.po_date.isoformat() if bill.po_date else None,
        "party_name": bill.party_name, "address": bill.address, "gst_no": bill.gst_no, "particulars": bill.particulars, "uom": bill.uom,
        "qty": float(bill.qty), "amount": float(bill.amount), "gst_percent": float(bill.gst_percent), "gst_amount": float(bill.gst_amount),
        "total_amount": float(bill.total_amount),
        "file_url": f"/uploads/project_bills/{bill.bill_filename}" if bill.bill_filename else None,
        "created_by": bill.created_by.name if bill.created_by else None,
        "payments": [_payment_dict(p) for p in bill.payments],
        "credit_notes": [_credit_note_dict(n) for n in bill.credit_notes],
        "received": float(sum((p.amount_received for p in bill.payments), Decimal(0))),
        "tds_total": float(sum((p.tds_amount for p in bill.payments), Decimal(0))),
        "base_left": float(max(base_left, Decimal(0))),
        "remaining": float(Decimal(0) if paid else remaining),
        "status": "paid" if paid else ("part" if bill.payments else "open"),
    }


def _client_address(client) -> str:
    place = ", ".join(x for x in (client.city, client.state) if x)
    if client.pincode:
        place = f"{place} - {client.pincode}" if place else client.pincode
    return "\n".join(x for x in (client.address, place) if x)


def _bills_body(project) -> dict:
    client = project.client
    bills = [bill_dict(b) for b in project.bills]
    return {
        "bills": bills,
        "can_record": g.user.is_admin,
        "client": {"party_name": client.name, "address": _client_address(client), "gst_no": client.gst_no or next((b.gst_no for b in reversed(project.bills) if b.gst_no), "")},
        "bill_types": [{"value": v, "label": label} for v, label in BILL_TYPES],
        "accounts": list(PAYMENT_ACCOUNTS), "modes": list(BILL_RECEIPT_MODES),
        "totals": {"billed": float(sum((b.total_amount for b in project.bills), Decimal(0))),
                   "received": round(sum(b["received"] for b in bills), 2), "remaining": round(sum(b["remaining"] for b in bills), 2)},
    }


@bp.get("/api/projects/<int:project_id>/bills")
def list_bills(project_id):
    return jsonify(_bills_body(_project_or_404(project_id)))


def _json_body():
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(415, "Send a JSON object")
    return payload


def _bill_values(project, payload, bill=None):
    """What a bill form says, checked: (the columns to set, the errors). `bill` is the one being edited - its own number is not a clash."""
    f = Fields(payload)
    f.text("bill_no", 60, required=True, label="the bill number")
    f.date("bill_date")
    f.choice("bill_type", [v for v, _label in BILL_TYPES])
    f.text("po_no", 60)
    f.date("po_date")
    f.text("party_name", 160, required=True, label="the party name")
    f.text("address", 600)
    f.text("gst_no", 20)
    f.text("particulars", 300, required=True, label="the particulars")
    f.text("uom", 20, required=True, label="the unit")
    errors = dict(f.errors)
    for name in ("bill_no", "bill_date", "bill_type", "party_name", "particulars", "uom"):
        if name not in f.data and name not in errors:
            errors[name] = "Fill this in"
    if f.data.get("bill_date") is None and "bill_date" not in errors:
        errors["bill_date"] = "Pick the bill date"
    if "gst_no" in f.data:
        f.data["gst_no"] = f.data["gst_no"].upper().replace(" ", "")
        if f.data["gst_no"] and (len(f.data["gst_no"]) != 15 or not f.data["gst_no"].isalnum()):
            errors["gst_no"] = "A GST number is 15 letters and digits"
    if f.data.get("bill_no") and any(b.bill_no.lower() == f.data["bill_no"].lower() for b in project.bills if b is not bill):
        errors["bill_no"] = "This project already has a bill with that number"
    qty = parse_money(payload.get("qty"), errors, "qty")
    if qty is not None and qty <= 0:
        errors["qty"] = "Enter a quantity greater than 0"
    amount = parse_money(payload.get("amount"), errors, "amount")
    if amount is not None and amount <= 0:
        errors["amount"] = "Enter an amount greater than 0"
    gst_percent = _percent(payload.get("gst_percent"), errors, "gst_percent")
    if errors:
        return None, errors
    gst_amount = _money(amount * gst_percent / 100)
    values = dict(
        bill_no=f.data["bill_no"], bill_date=f.data["bill_date"], bill_type=f.data["bill_type"], po_no=f.data.get("po_no", ""), po_date=f.data.get("po_date"),
        party_name=f.data["party_name"], address=f.data.get("address", ""), gst_no=f.data.get("gst_no", ""), particulars=f.data["particulars"],
        uom=f.data["uom"], qty=qty, amount=amount, gst_percent=_money(gst_percent), gst_amount=gst_amount, total_amount=amount + gst_amount)
    return values, None


def _refused(errors):
    return jsonify(error="Check the highlighted fields", fields=errors), 422


@bp.post("/api/projects/<int:project_id>/bills")
def add_bill(project_id):
    project = _project_or_404(project_id)
    values, errors = _bill_values(project, _json_body())
    if errors:
        return _refused(errors)
    bill = ProjectBill(project=project, created_by_code=g.user.code, **values)
    db.session.add(bill)
    db.session.commit()
    return jsonify({**_bills_body(project), "added_id": bill.id}), 201


@bp.patch("/api/projects/<int:project_id>/bills/<int:bill_id>")
def edit_bill(project_id, bill_id):
    """Correct a bill (kohal, 2026-12-22: "give edit option in add bill"). The admin or the accountant, as for raising one - and only until money
    is received against it (kohal, 2026-12-22: "edit and delete should only be available before payment received")."""
    project = _project_or_404(project_id)
    bill = _bill_or_404(project, bill_id)
    _refuse_once_paid(bill, "edited")
    values, errors = _bill_values(project, _json_body(), bill)
    if errors:
        return _refused(errors)
    for name, value in values.items():
        setattr(bill, name, value)
    db.session.commit()
    return jsonify(_bills_body(project))


def _refuse_once_paid(bill, what):
    if bill.payments:
        abort(409, f"This bill can't be {what} once a payment has been received against it")


@bp.delete("/api/projects/<int:project_id>/bills/<int:bill_id>")
def delete_bill(project_id, bill_id):
    """Remove a bill raised by mistake - only while nothing has been received against it, so no payment or Accounts entry is ever lost."""
    project = _project_or_404(project_id)
    bill = _bill_or_404(project, bill_id)
    _refuse_once_paid(bill, "deleted")
    filename = bill.bill_filename
    db.session.delete(bill)
    db.session.commit()
    if filename:
        delete_upload("project_bills", filename)
    return jsonify(_bills_body(project))


def _bill_or_404(project, bill_id):
    bill = db.session.get(ProjectBill, bill_id)
    if bill is None or bill.project_id != project.id:
        abort(404, "That bill no longer exists")
    return bill


@bp.post("/api/projects/<int:project_id>/bills/<int:bill_id>/file")
def attach_bill_file(project_id, bill_id):
    """Attach the bill itself (a PDF or a photo) - when it is raised or later; a new file replaces the old one."""
    bill = _bill_or_404(_project_or_404(project_id), bill_id)
    files = request.files.getlist("bill")
    if not files:
        abort(422, "Choose a file")
    try:
        filename = save_upload(files[0], "project_bills", allowed=DOCUMENT_TYPES)
    except UploadError as err:
        abort(422, err.message)
    if bill.bill_filename:
        delete_upload("project_bills", bill.bill_filename)
    bill.bill_filename = filename
    db.session.commit()
    return jsonify(bill=bill_dict(bill)), 201


@bp.delete("/api/projects/<int:project_id>/bills/<int:bill_id>/file")
def remove_bill_file(project_id, bill_id):
    bill = _bill_or_404(_project_or_404(project_id), bill_id)
    if bill.bill_filename:
        delete_upload("project_bills", bill.bill_filename)
        bill.bill_filename = None
        db.session.commit()
    return jsonify(bill=bill_dict(bill))


def _receipt_values(bill, payload, editing=None):
    """What a payment-received form says, checked: (the columns to set, the errors). `editing` is the receipt being corrected - the part of the bill
    it paid counts as free again while it is worked out."""
    f = Fields(payload)
    f.date("paid_date")
    f.choice("payment_account", PAYMENT_ACCOUNTS)
    f.choice("mode", BILL_RECEIPT_MODES)
    errors = dict(f.errors)
    for name, message in (("paid_date", "Pick the date it was received"), ("payment_account", "Choose the account it came into"), ("mode", "Choose how it was paid")):
        if name not in f.data and name not in errors:
            errors[name] = message
    if f.data.get("paid_date") is None and "paid_date" not in errors:
        errors["paid_date"] = "Pick the date it was received"
    elif f.data.get("paid_date") and f.data["paid_date"] > today_local():
        errors["paid_date"] = "That day hasn't happened yet"
    base_left = bill.amount - sum((p.base_amount for p in bill.payments if p is not editing), Decimal(0))
    percent = _percent(payload.get("base_percent"), errors, "base_percent", low=Decimal("0.001"), blank=None)
    if percent is None and "base_percent" not in errors:
        errors["base_percent"] = "Enter how much of the bill's amount this pays, in %"
    tds_percent = _percent(payload.get("tds_percent"), errors, "tds_percent")
    if base_left <= 0:
        errors["base_percent"] = "This bill is already fully paid"
    base_amount = None
    if percent is not None and "base_percent" not in errors:
        base_amount = _money(bill.amount * percent / 100)
        if abs(base_amount - base_left) <= SNAP:
            base_amount = base_left                                   # pays everything that was left, to the paisa
        elif base_amount > base_left:
            errors["base_percent"] = f"That is more than what is left of this bill ({_money(base_left * 100 / bill.amount)}%)"
    if errors:
        return None, errors
    gst_amount = _money(base_amount * bill.gst_percent / 100)
    tds_amount = _money(base_amount * tds_percent / 100)
    received = base_amount + gst_amount - tds_amount
    if received <= 0:
        return None, {"tds_percent": "The TDS can't be the whole amount"}
    return dict(
        base_percent=(base_amount * 100 / bill.amount).quantize(Decimal("0.001")), base_amount=base_amount, gst_percent=bill.gst_percent,
        gst_amount=gst_amount, tds_percent=tds_percent, tds_amount=tds_amount, amount_received=received,
        payment_account=f.data["payment_account"], mode=f.data["mode"], paid_date=f.data["paid_date"]), None


@bp.post("/api/projects/<int:project_id>/bills/<int:bill_id>/payments")
def add_bill_payment(project_id, bill_id):
    """Record money received against a bill. Admin only."""
    if not g.user.is_admin:
        abort(403, "Only the admin records a payment received.")
    project = _project_or_404(project_id)
    bill = _bill_or_404(project, bill_id)
    values, errors = _receipt_values(bill, _json_body())
    if errors:
        return _refused(errors)
    db.session.add(ProjectBillPayment(bill=bill, created_by_code=g.user.code, **values))
    db.session.commit()
    return jsonify(_bills_body(project)), 201


@bp.patch("/api/projects/<int:project_id>/bills/<int:bill_id>/payments/<int:payment_id>")
def edit_bill_payment(project_id, bill_id, payment_id):
    """Correct a payment received (kohal, 2026-12-22: "give edit option in ... payment received flow"). Admin only, as recording one is. Everything on it is
    worked out again from the bill; the Accounts page reads receipts live, so the money in there follows."""
    if not g.user.is_admin:
        abort(403, "Only the admin changes a payment received.")
    project = _project_or_404(project_id)
    bill = _bill_or_404(project, bill_id)
    payment = db.session.get(ProjectBillPayment, payment_id)
    if payment is None or payment.bill_id != bill.id:
        abort(404, "That payment no longer exists")
    if bill.credit_notes:
        abort(409, "A credit note has been added against this bill, so its payments can't be changed")
    values, errors = _receipt_values(bill, _json_body(), editing=payment)
    if errors:
        return _refused(errors)
    for name, value in values.items():
        setattr(payment, name, value)
    db.session.commit()
    return jsonify(_bills_body(project))


@bp.post("/api/projects/<int:project_id>/bills/<int:bill_id>/credit-notes")
def add_credit_note(project_id, bill_id):
    """Keep a credit note for what a client paid over the bill (kohal, 2026-12-22). Admin only - the excess is money in on Accounts. Only once the bill
    has been received in full: until then what came in is not more than what was billed. Sent as a form so the credit note's file can go with it."""
    if not g.user.is_admin:
        abort(403, "Only the admin adds a credit note.")
    project = _project_or_404(project_id)
    bill = _bill_or_404(project, bill_id)
    if bill_dict(bill)["status"] != "paid":
        abort(409, "Payment received is not more than the billed amount, so a credit note can't be uploaded.")
    f = Fields(request.form.to_dict())
    f.text("credit_note_no", 60, required=True, label="the credit note number")
    f.date("credit_note_date")
    f.choice("payment_account", PAYMENT_ACCOUNTS)
    f.choice("mode", BILL_RECEIPT_MODES)
    errors = dict(f.errors)
    for name, message in (("credit_note_no", "Fill this in"), ("credit_note_date", "Pick the credit note date"),
                          ("payment_account", "Choose the account it came into"), ("mode", "Choose how it was paid")):
        if name not in f.data and name not in errors:
            errors[name] = message
    if f.data.get("credit_note_date") is None and "credit_note_date" not in errors:
        errors["credit_note_date"] = "Pick the credit note date"
    elif f.data.get("credit_note_date") and f.data["credit_note_date"] > today_local():
        errors["credit_note_date"] = "That day hasn't happened yet"
    amount = parse_money(request.form.get("amount"), errors, "amount")
    if amount is not None and amount <= 0:
        errors["amount"] = "Enter the extra amount received"
    upload = request.files.get("credit_note_file")
    filename = None
    if not errors and upload and upload.filename:
        try:
            filename = save_upload(upload, "project_credit_notes", allowed=DOCUMENT_TYPES)
        except UploadError as err:
            errors["credit_note_file"] = err.message
    if errors:
        return _refused(errors)
    db.session.add(ProjectBillCreditNote(
        bill=bill, credit_note_no=f.data["credit_note_no"], credit_note_date=f.data["credit_note_date"], amount=amount,
        payment_account=f.data["payment_account"], mode=f.data["mode"], filename=filename, created_by_code=g.user.code))
    db.session.commit()
    return jsonify(_bills_body(project)), 201
