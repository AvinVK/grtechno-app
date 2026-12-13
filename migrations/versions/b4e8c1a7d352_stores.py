"""Stock stores (kohal, 2026-12-13: "Nagpur store, Dhanbad store, Virtual local store ... in inventory, give filter to choose which store").

A new `stores` table with the three stores, and a store on every stock entry: material_movements.store_id (every entry already on file
becomes the Nagpur store's, through the column's default - no existing row is rewritten), plus the store a material purchase is stocked
into on cash_purchases and admin_purchases (empty on older rows). Only a new table and new columns; nothing existing is changed.

Revision ID: b4e8c1a7d352
Revises: a4d9e2c7b615
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = 'b4e8c1a7d352'
down_revision = 'a4d9e2c7b615'
branch_labels = None
depends_on = None

STORES = [(1, 'Nagpur store', False), (2, 'Dhanbad store', False), (3, 'Virtual local store', True)]


def upgrade():
    stores = op.create_table(
        'stores',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=60), nullable=False),
        sa.Column('is_virtual', sa.Boolean(), server_default='0', nullable=False),
        sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.bulk_insert(stores, [{'id': i, 'name': name, 'is_virtual': virtual, 'sort_order': i} for i, name, virtual in STORES])
    op.add_column('material_movements', sa.Column('store_id', sa.Integer(), server_default='1', nullable=False))
    op.create_index('ix_material_movements_store_id', 'material_movements', ['store_id'])
    op.add_column('cash_purchases', sa.Column('store_id', sa.Integer(), nullable=True))
    op.add_column('admin_purchases', sa.Column('store_id', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('admin_purchases', 'store_id')
    op.drop_column('cash_purchases', 'store_id')
    op.drop_index('ix_material_movements_store_id', table_name='material_movements')
    op.drop_column('material_movements', 'store_id')
    op.drop_table('stores')
