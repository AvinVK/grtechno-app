"""Credit notes on a project bill - the extra a client paid over what was billed (kohal, 2026-12-22). One new table.
Only adds: nothing existing is changed or removed.

Revision ID: e7b3c9d1f452
Revises: d5f1a8c3b724
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = 'e7b3c9d1f452'
down_revision = 'd5f1a8c3b724'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'project_bill_credit_notes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bill_id', sa.Integer(), nullable=False),
        sa.Column('credit_note_no', sa.String(length=60), nullable=False),
        sa.Column('credit_note_date', sa.Date(), nullable=False),
        sa.Column('amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('payment_account', sa.String(length=40), nullable=False),
        sa.Column('mode', sa.String(length=40), server_default='', nullable=False),
        sa.Column('filename', sa.String(length=80), nullable=True),
        sa.Column('created_by_code', sa.String(length=4), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['bill_id'], ['project_bills.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by_code'], ['users.code'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_project_bill_credit_notes_bill_id'), 'project_bill_credit_notes', ['bill_id'], unique=False)


def downgrade():
    pass      # nothing is ever dropped from a live database (see test_migration_safety)
