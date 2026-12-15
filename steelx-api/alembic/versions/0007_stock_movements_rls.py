"""Data controls.

C10 — stock_movements: an append-only record of every change to a stock line's quantity, written by a
trigger on stock_lines so no code path can skip it. The app labels the reason (dispatch, sold out,
approval…) with set_config('steelx.move', …) inside the same transaction.

C06 — row-level security as a second layer behind the query checks. While a company user's request runs,
the app sets steelx.org_id to their company; these tables then only show that company's rows. With no
company set (Steel Exchange staff, background jobs, sign-in) the policies don't narrow anything.
FORCE makes the table owner (the app's database role) subject to the policies too. A PostgreSQL
superuser always bypasses RLS, so the app must never connect as one.

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

ORG = "steelx_org()"
# table -> who may see and write its rows
POLICIES = {
    "enquiries": f"buyer_org_id = {ORG}",
    "orders": f"buyer_org_id = {ORG} OR stockist_org_id = {ORG} OR nbfc_org_id = {ORG}",
    "deals": f"buyer_org_id = {ORG} OR stockist_org_id = {ORG} OR EXISTS (SELECT 1 FROM orders o WHERE o.deal_id = deals.id)",
    "quotes": f"buyer_org_id = {ORG} OR stockist_org_id = {ORG}",
    "dispatches": "EXISTS (SELECT 1 FROM orders o WHERE o.id = dispatches.order_id)",
    "payments": "EXISTS (SELECT 1 FROM orders o WHERE o.id = payments.order_id)",
    "cancellations": "EXISTS (SELECT 1 FROM orders o WHERE o.id = cancellations.order_id)",
    "disputes": "EXISTS (SELECT 1 FROM orders o WHERE o.id = disputes.order_id)",
    "dispute_messages": "EXISTS (SELECT 1 FROM disputes d WHERE d.id = dispute_messages.dispute_id)",
    "emi_installments": f"buyer_org_id = {ORG} OR nbfc_org_id = {ORG}",
    "documents": f"org_id = {ORG} OR requested_by_nbfc = {ORG}",
    "consent_records": f"org_id = {ORG}",
    "stock_movements": f"org_id = {ORG}",
}


def upgrade() -> None:
    op.create_table(
        'stock_movements',
        sa.Column('id', sa.UUID(), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('stock_line_id', sa.UUID(), sa.ForeignKey('stock_lines.id'), nullable=False, index=True),
        sa.Column('org_id', sa.UUID(), nullable=False, index=True),
        sa.Column('warehouse_id', sa.UUID(), nullable=False),
        sa.Column('item_id', sa.UUID(), nullable=False),
        sa.Column('brand_id', sa.UUID()),
        sa.Column('old_qty', sa.Numeric(14, 3), nullable=False),
        sa.Column('new_qty', sa.Numeric(14, 3), nullable=False),
        sa.Column('delta', sa.Numeric(14, 3), nullable=False),
        sa.Column('reason', sa.String(32), nullable=False),
        sa.Column('ref', sa.String(64)),
        sa.Column('actor', sa.UUID()),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.execute("""
        CREATE OR REPLACE FUNCTION steelx_stock_movement() RETURNS trigger AS $$
        DECLARE old_q numeric := CASE WHEN TG_OP = 'INSERT' THEN 0 ELSE OLD.qty_mt END;
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.qty_mt IS NOT DISTINCT FROM OLD.qty_mt THEN RETURN NEW; END IF;
            INSERT INTO stock_movements (stock_line_id, org_id, warehouse_id, item_id, brand_id, old_qty, new_qty, delta, reason, ref, actor)
            VALUES (NEW.id, NEW.org_id, NEW.warehouse_id, NEW.item_id, NEW.brand_id, old_q, NEW.qty_mt, NEW.qty_mt - old_q,
                    COALESCE(NULLIF(current_setting('steelx.move', true), ''), CASE WHEN TG_OP = 'INSERT' THEN 'new_line' ELSE 'stock_update' END),
                    NULLIF(current_setting('steelx.move_ref', true), ''),
                    COALESCE(NULLIF(current_setting('steelx.actor', true), '')::uuid, NEW.updated_by));
            RETURN NEW;
        END; $$ LANGUAGE plpgsql;
    """)
    op.execute("CREATE TRIGGER stock_lines_movement AFTER INSERT OR UPDATE OF qty_mt ON stock_lines "
               "FOR EACH ROW EXECUTE FUNCTION steelx_stock_movement()")
    op.execute("CREATE TRIGGER stock_movements_append_only BEFORE UPDATE OR DELETE ON stock_movements "
               "FOR EACH ROW EXECUTE FUNCTION steelx_block_modify()")
    # Opening balance for lines that exist already.
    op.execute("""
        INSERT INTO stock_movements (stock_line_id, org_id, warehouse_id, item_id, brand_id, old_qty, new_qty, delta, reason, actor)
        SELECT id, org_id, warehouse_id, item_id, brand_id, 0, qty_mt, qty_mt, 'opening', updated_by FROM stock_lines
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION steelx_org() RETURNS uuid AS $$
            SELECT NULLIF(current_setting('steelx.org_id', true), '')::uuid
        $$ LANGUAGE sql STABLE;
    """)
    for table, rule in POLICIES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_company ON {table} USING ({ORG} IS NULL OR {rule}) WITH CHECK ({ORG} IS NULL OR {rule})")


def downgrade() -> None:
    for table in POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {table}_company ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS steelx_org()")
    op.execute("DROP TRIGGER IF EXISTS stock_lines_movement ON stock_lines")
    op.execute("DROP FUNCTION IF EXISTS steelx_stock_movement()")
    op.drop_table('stock_movements')
