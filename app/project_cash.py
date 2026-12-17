"""A project expense, or part of a commission, paid by someone who isn't the admin (kohal, 2026-12-16: "people we allocate cash (project
manager and accountant), they have access to choose bank account to deduct expense from. That shouldnt be happening" - it comes out of
their own cash once the admin approves it, "and have a subtab of expense approval").

What waits is a CashPurchase carrying the project's details, so it shows in that person's own cash history like anything else they spent.
Nothing reaches the project until the admin approves it: apply() then writes the expense (or the commission part) and the cash is counted as
spent. No bank account is named anywhere - the money left one when the cash was given (CashTopup)."""

from decimal import Decimal

from .extensions import db
from .models import CashPurchase, CommissionPayment, Project, ProjectExpense, Worker, utcnow

NO_CASH = "No cash has been given to you yet."


def cash_account_of(user):
    worker = Worker.query.filter_by(user_code=user.code).first()
    return worker.cash_account if worker else None


def waiting(project_id):
    return CashPurchase.query.filter_by(project_id=project_id, status="pending").order_by(CashPurchase.created_at, CashPurchase.id).all()


def waiting_on(commission_id) -> Decimal:
    """How much of a commission is already waiting for approval."""
    rows = CashPurchase.query.filter_by(commission_id=commission_id, status="pending").all()
    return sum((r.amount for r in rows), Decimal(0))


def ask(account, project, *, title, amount, entry_date, created_by_code, note="", category="", paid_to="", commission_id=None):
    row = CashPurchase(account=account, project_id=project.id, commission_id=commission_id, expense_category=category, paid_to=paid_to,
                       material_name=title[:120], category="other", amount=amount, entry_date=entry_date, note=note[:500],
                       created_by_code=created_by_code, status="pending")
    db.session.add(row)
    return row


def apply(purchase):
    """Put an approved entry on its project. Returns why it can't be, or None once it is written (the caller commits)."""
    project = db.session.get(Project, purchase.project_id)
    if project is None:
        return "That project no longer exists - reject this entry."
    if purchase.commission_id is None:
        expense = ProjectExpense(project=project, kind="expense", category=purchase.expense_category, person_name=purchase.paid_to,
                                 percent=Decimal("0"), basis_amount=Decimal("0"), amount=purchase.amount, entry_date=purchase.entry_date,
                                 note=purchase.note, created_by_code=purchase.created_by_code)
        db.session.add(expense)
        db.session.flush()
        purchase.project_expense_id = expense.id
        return None
    commission = ProjectExpense.query.filter_by(id=purchase.commission_id, project_id=project.id, kind="commission").first()
    if commission is None:
        return "That commission was removed - reject this entry."
    left = commission.amount - commission.paid_total
    if purchase.amount > left:
        return f"Only {left:,.0f} is still owed on this commission - reject this entry."
    payment = CommissionPayment(expense=commission, amount=purchase.amount, paid_date=purchase.entry_date, payment_account="",
                                note=purchase.note[:300], created_by_code=purchase.created_by_code)
    db.session.add(payment)
    db.session.flush()
    purchase.commission_payment_id = payment.id
    return None


def funding(column, value):
    """The approved cash entry behind an expense or a commission part, or None when it wasn't paid from anyone's cash."""
    return CashPurchase.query.filter(column == value, CashPurchase.status == "approved").first()


def give_back(purchase, admin_code):
    """The admin removed what this paid for: the money returns to the person's cash, and their history says so."""
    purchase.account.spent_total -= purchase.amount
    purchase.status, purchase.approved_by_code, purchase.approved_at = "rejected", admin_code, utcnow()
    purchase.project_expense_id = purchase.commission_payment_id = None
    purchase.note = " · ".join(x for x in (purchase.note, "Removed from the project") if x)[:500]


def forget_project(project_id, admin_code):
    """The project is being deleted: what was waiting is turned down, and nothing keeps pointing at its id."""
    for purchase in CashPurchase.query.filter_by(project_id=project_id).all():
        if purchase.status == "pending":
            purchase.status, purchase.approved_by_code, purchase.approved_at = "rejected", admin_code, utcnow()
        purchase.project_id = purchase.commission_id = purchase.project_expense_id = purchase.commission_payment_id = None
