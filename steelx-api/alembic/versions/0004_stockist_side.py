"""Stockist side: brand-wise stock lines, held quantity, warehouse services, enquiry detail on
requirements, quote/deal detail (brand, services, GST basis) and append-only dispatch records.

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

ZERO = "'00000000-0000-0000-0000-000000000000'::uuid"


def upgrade() -> None:
    # ---- stock lines: one line per warehouse x item x brand (decision v1.8)
    op.add_column('stock_lines', sa.Column('brand_id', sa.UUID(), sa.ForeignKey('master_records.id'), nullable=True))
    op.add_column('stock_lines', sa.Column('held_mt', sa.Numeric(12, 3), nullable=False, server_default='0'))
    op.add_column('stock_lines', sa.Column('rate_updated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('stock_lines', sa.Column('qty_confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('stock_lines', sa.Column('version', sa.Integer(), nullable=False, server_default='1'))
    op.execute("UPDATE stock_lines SET rate_updated_at = updated_at, qty_confirmed_at = updated_at")
    op.drop_constraint('uq_stock_wh_item', 'stock_lines', type_='unique')
    op.execute(f"CREATE UNIQUE INDEX uq_stock_wh_item_brand ON stock_lines (warehouse_id, item_id, COALESCE(brand_id, {ZERO}))")
    op.create_check_constraint('ck_stock_rate_positive', 'stock_lines', 'rate > 0')
    op.create_check_constraint('ck_stock_qty_not_below_held', 'stock_lines', 'qty_mt >= held_mt AND held_mt >= 0')

    op.add_column('rate_history', sa.Column('brand_id', sa.UUID(), nullable=True))
    op.add_column('rate_history', sa.Column('how', sa.String(length=16), nullable=True))      # manual | bulk | approval | new
    op.add_column('rate_history', sa.Column('batch', sa.String(length=20), nullable=True))
    op.add_column('rate_history', sa.Column('approved_by', sa.UUID(), nullable=True))

    # ---- product changes from Stockist admins (owner approval)
    op.add_column('product_changes', sa.Column('kind', sa.String(length=16), nullable=False, server_default='update'))
    op.add_column('product_changes', sa.Column('stock_line_id', sa.UUID(), sa.ForeignKey('stock_lines.id'), nullable=True))
    op.add_column('product_changes', sa.Column('brand_id', sa.UUID(), nullable=True))
    op.add_column('product_changes', sa.Column('decided_by', sa.UUID(), nullable=True))
    op.add_column('product_changes', sa.Column('reject_reason', sa.String(length=255), nullable=True))
    op.add_column('product_changes', sa.Column('batch', sa.String(length=20), nullable=True))

    # ---- services a warehouse offers (priced per MT)
    op.create_table(
        'warehouse_services',
        sa.Column('warehouse_id', sa.UUID(), sa.ForeignKey('warehouses.id'), primary_key=True),
        sa.Column('service', sa.String(length=12), primary_key=True),   # loading | transport | unloading
        sa.Column('mode', sa.String(length=12), nullable=False),          # free | per_mt | on_request | not_offered
        sa.Column('rate', sa.Numeric(12, 2), nullable=True),
        sa.Column('updated_by', sa.UUID(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("service in ('loading','transport','unloading')", name='ck_wsvc_service'),
        sa.CheckConstraint("mode in ('free','per_mt','on_request','not_offered')", name='ck_wsvc_mode'),
        sa.CheckConstraint("(mode = 'per_mt' AND rate > 0) OR (mode <> 'per_mt' AND rate IS NULL)", name='ck_wsvc_rate'),
    )

    # ---- requirements carry the enquiry detail the buyer submitted (snapshot)
    op.add_column('requirements', sa.Column('enquiry_no', sa.String(length=20), nullable=True))
    op.add_column('requirements', sa.Column('line_no', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('requirements', sa.Column('spec', pg.JSONB(), nullable=True))
    op.add_column('requirements', sa.Column('manufacturer_rule', pg.JSONB(), nullable=True))
    op.add_column('requirements', sa.Column('services_wanted', pg.JSONB(), nullable=True))
    op.add_column('requirements', sa.Column('address', sa.Text(), nullable=True))
    op.add_column('requirements', sa.Column('note', sa.Text(), nullable=True))
    op.create_index('ix_requirements_enquiry_no', 'requirements', ['enquiry_no'])

    # ---- quotes and deals: brand offered, services block, GST basis
    op.add_column('quotes', sa.Column('brand_id', sa.UUID(), nullable=True))
    op.add_column('quotes', sa.Column('stock_line_id', sa.UUID(), nullable=True))
    op.add_column('quotes', sa.Column('services', pg.JSONB(), nullable=True))
    op.add_column('quotes', sa.Column('quoted_incl_gst', sa.Numeric(12, 2), nullable=True))
    op.add_column('quotes', sa.Column('credit_days', sa.Integer(), nullable=True))
    op.add_column('deals', sa.Column('warehouse_id', sa.UUID(), nullable=True))
    op.add_column('deals', sa.Column('brand_id', sa.UUID(), nullable=True))
    op.add_column('deals', sa.Column('stock_line_id', sa.UUID(), nullable=True))
    op.add_column('deals', sa.Column('held_mt', sa.Numeric(12, 3), nullable=False, server_default='0'))
    op.add_column('deals', sa.Column('services', pg.JSONB(), nullable=True))

    # ---- orders: stockist confirms the NBFC payment before dispatch
    op.add_column('orders', sa.Column('payment_confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('orders', sa.Column('payment_confirmed_by', sa.UUID(), nullable=True))

    # ---- dispatches: one row per vehicle; partial dispatch allowed; never edited
    op.create_table(
        'dispatches',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('order_id', sa.UUID(), sa.ForeignKey('orders.id'), nullable=False, index=True),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('qty_mt', sa.Numeric(12, 3), nullable=False),
        sa.Column('vehicle_no', sa.String(length=20), nullable=False),
        sa.Column('lr_no', sa.String(length=40), nullable=True),
        sa.Column('transporter', sa.String(length=120), nullable=True),
        sa.Column('photos', pg.JSONB(), nullable=True),
        sa.Column('weighbridge', pg.JSONB(), nullable=True),
        sa.Column('note', sa.String(length=255), nullable=True),
        sa.Column('by_user', sa.UUID(), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('order_id', 'seq', name='uq_dispatch_seq'),
        sa.CheckConstraint('qty_mt > 0', name='ck_dispatch_qty'),
    )
    op.execute("CREATE TRIGGER dispatches_append_only BEFORE UPDATE OR DELETE ON dispatches "
               "FOR EACH ROW EXECUTE FUNCTION steelx_block_modify()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS dispatches_append_only ON dispatches")
    op.drop_table('dispatches')
    op.drop_column('orders', 'payment_confirmed_by')
    op.drop_column('orders', 'payment_confirmed_at')
    for c in ('services', 'held_mt', 'stock_line_id', 'brand_id', 'warehouse_id'):
        op.drop_column('deals', c)
    for c in ('credit_days', 'quoted_incl_gst', 'services', 'stock_line_id', 'brand_id'):
        op.drop_column('quotes', c)
    op.drop_index('ix_requirements_enquiry_no', 'requirements')
    for c in ('note', 'address', 'services_wanted', 'manufacturer_rule', 'spec', 'line_no', 'enquiry_no'):
        op.drop_column('requirements', c)
    op.drop_table('warehouse_services')
    for c in ('batch', 'reject_reason', 'decided_by', 'brand_id', 'stock_line_id', 'kind'):
        op.drop_column('product_changes', c)
    for c in ('approved_by', 'batch', 'how', 'brand_id'):
        op.drop_column('rate_history', c)
    op.drop_constraint('ck_stock_qty_not_below_held', 'stock_lines', type_='check')
    op.drop_constraint('ck_stock_rate_positive', 'stock_lines', type_='check')
    op.execute("DROP INDEX IF EXISTS uq_stock_wh_item_brand")
    # Brand-wise lines can't fold back into one line per item, and their rate history is append-only.
    dup = op.get_bind().execute(sa.text(
        "SELECT count(*) FROM (SELECT 1 FROM stock_lines GROUP BY warehouse_id, item_id HAVING count(*) > 1) d")).scalar()
    if dup:
        raise RuntimeError(f"{dup} items have more than one brand at a warehouse; restore a backup instead of downgrading.")
    op.create_unique_constraint('uq_stock_wh_item', 'stock_lines', ['warehouse_id', 'item_id'])
    for c in ('version', 'qty_confirmed_at', 'rate_updated_at', 'held_mt', 'brand_id'):
        op.drop_column('stock_lines', c)
