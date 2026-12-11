"""When each payment was entered (kohal, 2026-12-11: "i want timestamps like hh:mm:ss for every account transaction") - for the three kinds of
money entry that never kept a time: a project's payment steps, a worker's salary / wages log, and a lead's advance. Three new empty columns;
nothing existing is changed (the time of an older entry is worked out when it is read - see app/accounts.py).

Revision ID: a4d9e2c7b615
Revises: f6a9d3b25c82
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = 'a4d9e2c7b615'
down_revision = 'f6a9d3b25c82'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('project_payments', sa.Column('recorded_at', sa.DateTime(), nullable=True))
    op.add_column('worker_payments', sa.Column('recorded_at', sa.DateTime(), nullable=True))
    op.add_column('leads', sa.Column('advance_recorded_at', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('leads', 'advance_recorded_at')
    op.drop_column('worker_payments', 'recorded_at')
    op.drop_column('project_payments', 'recorded_at')
