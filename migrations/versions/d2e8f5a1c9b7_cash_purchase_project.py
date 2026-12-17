"""A project expense or commission part waiting on the admin's approval (kohal, 2026-12-16: whoever we allocate cash to pays from that
cash, not from a bank account, and it waits in Expense approval).

New columns on cash_purchases, all empty for everything already on file. Only new columns; nothing existing is changed.

Revision ID: d2e8f5a1c9b7
Revises: c7a1f9d3b264
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = 'd2e8f5a1c9b7'
down_revision = 'c7a1f9d3b264'
branch_labels = None
depends_on = None

_IDS = ('project_id', 'commission_id', 'project_expense_id', 'commission_payment_id')


def upgrade():
    for name in _IDS:
        op.add_column('cash_purchases', sa.Column(name, sa.Integer(), nullable=True))
    op.add_column('cash_purchases', sa.Column('expense_category', sa.String(length=40), server_default='', nullable=False))
    op.add_column('cash_purchases', sa.Column('paid_to', sa.String(length=120), server_default='', nullable=False))


def downgrade():
    for name in ('paid_to', 'expense_category') + _IDS:
        op.drop_column('cash_purchases', name)
