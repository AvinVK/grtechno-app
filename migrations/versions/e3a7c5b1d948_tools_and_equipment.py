"""Tools and equipment (kohal, 2026-12-17: "a new module: tools and equipment management") - the two tables, the module, and project managers
getting it. Only adds: nothing existing is changed or removed.

Revision ID: e3a7c5b1d948
Revises: d2e8f5a1c9b7
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = 'e3a7c5b1d948'
down_revision = 'd2e8f5a1c9b7'
branch_labels = None
depends_on = None

# Copied from app/reference_data.py on purpose: a migration must not depend on app code.
TOOLS_MODULE = {
    'key': 'tools', 'name': 'Tools & equipment', 'icon': 'tools', 'path': '/tools',
    'sort_order': 7, 'is_active': True, 'admin_only': False, 'in_nav': False,     # no tile: it sits inside the Inventory tab
}


def upgrade():
    op.create_table(
        'tools',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('description', sa.String(length=300), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'tool_entries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=10), nullable=False),
        sa.Column('tool_id', sa.Integer(), nullable=False),
        sa.Column('qty', sa.Integer(), server_default='1', nullable=False),
        sa.Column('entry_date', sa.Date(), nullable=False),
        sa.Column('from_worker_id', sa.Integer(), nullable=True),
        sa.Column('from_name', sa.String(length=120), server_default='', nullable=False),
        sa.Column('to_worker_id', sa.Integer(), nullable=True),
        sa.Column('to_name', sa.String(length=120), server_default='', nullable=False),
        sa.Column('rate', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('supplier', sa.String(length=120), server_default='', nullable=False),
        sa.Column('payment_account', sa.String(length=40), server_default='', nullable=False),
        sa.Column('purpose', sa.String(length=200), server_default='', nullable=False),
        sa.Column('remark', sa.String(length=500), server_default='', nullable=False),
        sa.Column('cash_purchase_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=10), server_default='pending', nullable=False),
        sa.Column('created_by_code', sa.String(length=4), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('approved_by_code', sa.String(length=4), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['tool_id'], ['tools.id']),
        sa.ForeignKeyConstraint(['created_by_code'], ['users.code'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['approved_by_code'], ['users.code'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    for column in ('kind', 'tool_id', 'from_worker_id', 'to_worker_id'):
        op.create_index(op.f(f'ix_tool_entries_{column}'), 'tool_entries', [column], unique=False)

    modules = sa.table('modules', sa.column('key'), sa.column('name'), sa.column('icon'), sa.column('path'),
                        sa.column('sort_order'), sa.column('is_active'), sa.column('admin_only'), sa.column('in_nav'))
    op.bulk_insert(modules, [TOOLS_MODULE])
    # The project manager roles (the Chandrapur one is a custom role that may not exist) - only where the role exists and has no row yet.
    op.get_bind().execute(sa.text("""
        INSERT INTO role_modules (role_key, module_key, write_access)
        SELECT r.key, 'tools', 1 FROM roles r
        WHERE r.key IN ('project_manager', 'project_manager_chandrapur')
          AND NOT EXISTS (SELECT 1 FROM role_modules x WHERE x.role_key = r.key AND x.module_key = 'tools')
    """))


def downgrade():
    op.get_bind().execute(sa.text("DELETE FROM role_modules WHERE module_key = 'tools'"))
    op.get_bind().execute(sa.text("DELETE FROM modules WHERE key = 'tools'"))
    op.drop_table('tool_entries')
    op.drop_table('tools')
