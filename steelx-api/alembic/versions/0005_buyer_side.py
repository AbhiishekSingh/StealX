"""Buyer side: enquiries (cart header + saved drafts), links from requirements to their enquiry,
current order quantity (a buyer can reduce it while the NBFC holds the order) and the EMI schedule.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'enquiries',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('enquiry_no', sa.String(length=20), nullable=False, unique=True),
        sa.Column('buyer_org_id', sa.UUID(), sa.ForeignKey('organisations.id'), nullable=False, index=True),
        sa.Column('kind', sa.String(length=10), nullable=False, server_default='post'),   # post | direct
        sa.Column('target_org_id', sa.UUID(), sa.ForeignKey('organisations.id'), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='draft'),  # draft | submitted | closed
        sa.Column('delivery_warehouse_id', sa.UUID(), sa.ForeignKey('warehouses.id'), nullable=True),
        sa.Column('address', sa.Text(), nullable=True),
        sa.Column('city', sa.String(length=80), nullable=True),
        sa.Column('state', sa.String(length=60), nullable=True),
        sa.Column('required_by', sa.Date(), nullable=True),
        sa.Column('open_hours', sa.Integer(), nullable=True),
        sa.Column('services_wanted', pg.JSONB(), nullable=True),
        sa.Column('lines', pg.JSONB(), nullable=True),        # draft lines; after submit each line is a requirement
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('submitted_by', sa.UUID(), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('close_reason', sa.String(length=255), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.CheckConstraint("status in ('draft','submitted','closed')", name='ck_enquiry_status'),
    )
    op.add_column('requirements', sa.Column('enquiry_id', sa.UUID(), sa.ForeignKey('enquiries.id'), nullable=True))
    op.add_column('requirements', sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('requirements', sa.Column('close_reason', sa.String(length=255), nullable=True))
    op.add_column('requirements', sa.Column('qty_unit', sa.String(length=4), nullable=False, server_default='MT'))
    op.create_index('ix_requirements_enquiry_id', 'requirements', ['enquiry_id'])

    op.add_column('orders', sa.Column('qty_mt', sa.Numeric(12, 3), nullable=True))
    op.execute("UPDATE orders o SET qty_mt = d.qty_mt FROM deals d WHERE d.id = o.deal_id")

    op.create_table(
        'emi_installments',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('order_id', sa.UUID(), sa.ForeignKey('orders.id'), nullable=False, index=True),
        sa.Column('buyer_org_id', sa.UUID(), sa.ForeignKey('organisations.id'), nullable=False, index=True),
        sa.Column('nbfc_org_id', sa.UUID(), sa.ForeignKey('organisations.id'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('principal', sa.Numeric(14, 2), nullable=True),
        sa.Column('interest', sa.Numeric(14, 2), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False, server_default='due'),  # due | paid | overdue
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('order_id', 'seq', name='uq_emi_order_seq'),
        sa.CheckConstraint('amount > 0', name='ck_emi_amount'),
    )


def downgrade() -> None:
    op.drop_table('emi_installments')
    op.drop_column('orders', 'qty_mt')
    op.drop_index('ix_requirements_enquiry_id', 'requirements')
    for c in ('qty_unit', 'close_reason', 'closed_at', 'enquiry_id'):
        op.drop_column('requirements', c)
    op.drop_table('enquiries')
