"""A client's GST number - one new column on clients, empty for everyone to start with.
Only adds: nothing existing is changed or removed.

Revision ID: d5f1a8c3b724
Revises: c8e2f4a6b913
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = 'd5f1a8c3b724'
down_revision = 'c8e2f4a6b913'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('clients', sa.Column('gst_no', sa.String(length=20), server_default='', nullable=False))


def downgrade():
    pass      # nothing is ever dropped from a live database (see test_migration_safety)
