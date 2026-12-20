"""Project billing (kohal, 2026-12-20: RA / final bills on a project, and the money received against each) - two new tables.
Only adds: nothing existing is changed or removed.

Revision ID: a4b9d2c7e601
Revises: e3a7c5b1d948
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa

revision = 'a4b9d2c7e601'
down_revision = 'e3a7c5b1d948'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'project_bills',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('bill_no', sa.String(length=60), nullable=False),
        sa.Column('bill_date', sa.Date(), nullable=False),
        sa.Column('bill_type', sa.String(length=10), server_default='ra', nullable=False),
        sa.Column('po_no', sa.String(length=60), server_default='', nullable=False),
        sa.Column('po_date', sa.Date(), nullable=True),
        sa.Column('party_name', sa.String(length=160), server_default='', nullable=False),
        sa.Column('address', sa.Text(), server_default='', nullable=False),
        sa.Column('gst_no', sa.String(length=20), server_default='', nullable=False),
        sa.Column('particulars', sa.String(length=300), nullable=False),
        sa.Column('uom', sa.String(length=20), server_default='', nullable=False),
        sa.Column('qty', sa.Numeric(precision=14, scale=3), server_default='0', nullable=False),
        sa.Column('amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('gst_percent', sa.Numeric(precision=5, scale=2), server_default='0', nullable=False),
        sa.Column('gst_amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('total_amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('created_by_code', sa.String(length=4), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by_code'], ['users.code'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_project_bills_project_id', 'project_bills', ['project_id'])
    op.create_table(
        'project_bill_payments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bill_id', sa.Integer(), nullable=False),
        sa.Column('base_percent', sa.Numeric(precision=7, scale=3), server_default='0', nullable=False),
        sa.Column('base_amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('gst_percent', sa.Numeric(precision=5, scale=2), server_default='0', nullable=False),
        sa.Column('gst_amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('tds_percent', sa.Numeric(precision=5, scale=2), server_default='0', nullable=False),
        sa.Column('tds_amount', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('amount_received', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
        sa.Column('payment_account', sa.String(length=40), nullable=False),
        sa.Column('mode', sa.String(length=40), server_default='', nullable=False),
        sa.Column('paid_date', sa.Date(), nullable=False),
        sa.Column('created_by_code', sa.String(length=4), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['bill_id'], ['project_bills.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by_code'], ['users.code'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_project_bill_payments_bill_id', 'project_bill_payments', ['bill_id'])


def downgrade():
    op.drop_table('project_bill_payments')
    op.drop_table('project_bills')
