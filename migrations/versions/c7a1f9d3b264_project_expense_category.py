"""What kind of expense it was (kohal, 2026-12-16: "make provision for adding expenses to a project - transportation, travelling,
core cutting, misc expenses").

One new column on project_expenses, empty for everything already on file (commissions, and the plain expenses entered before this).
Only a new column; nothing existing is changed.

Revision ID: c7a1f9d3b264
Revises: b4e8c1a7d352
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = 'c7a1f9d3b264'
down_revision = 'b4e8c1a7d352'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('project_expenses', sa.Column('category', sa.String(length=40), server_default='', nullable=False))


def downgrade():
    op.drop_column('project_expenses', 'category')
