"""A project bill can carry its own file (the PDF or photo of the bill sent to the client) - one new optional column.
Only adds: nothing existing is changed or removed.

Revision ID: c8e2f4a6b913
Revises: a4b9d2c7e601
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa

revision = 'c8e2f4a6b913'
down_revision = 'a4b9d2c7e601'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('project_bills', sa.Column('bill_filename', sa.String(length=80), nullable=True))


def downgrade():
    pass      # nothing is ever dropped from a live database (see test_migration_safety)
