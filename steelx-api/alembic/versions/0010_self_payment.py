"""Self-payment (buyer pays the stockist directly, no NBFC). Payment terms set by the stockist: advance (pay before
dispatch), on delivery, or credit days. Orders remember how they are paid; payments record who reported them.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('organisations', sa.Column('default_pay_terms', sa.String(12), nullable=False, server_default='advance'))
    op.add_column('organisations', sa.Column('default_credit_days', sa.Integer))
    op.add_column('quotes', sa.Column('pay_terms', sa.String(12)))
    for t in ('deals', 'orders'):
        op.add_column(t, sa.Column('payment_mode', sa.String(8), nullable=False, server_default='nbfc'))
        op.add_column(t, sa.Column('pay_terms', sa.String(12)))
        op.add_column(t, sa.Column('credit_days', sa.Integer))
    op.add_column('orders', sa.Column('pay_due_at', sa.DateTime(timezone=True)))
    op.add_column('orders', sa.Column('pay_reminded_at', sa.DateTime(timezone=True)))
    op.add_column('orders', sa.Column('buyer_paid_at', sa.DateTime(timezone=True)))
    op.add_column('payments', sa.Column('source', sa.String(10), nullable=False, server_default='nbfc'))
    op.add_column('payments', sa.Column('reported_by', sa.UUID()))
    op.add_column('payments', sa.Column('proof', JSONB))
    op.add_column('payments', sa.Column('paid_on', sa.Date()))
    op.create_check_constraint('ck_org_pay_terms', 'organisations', "default_pay_terms IN ('advance','on_delivery','credit')")
    op.create_check_constraint('ck_deal_payment_mode', 'deals', "payment_mode IN ('nbfc','self')")
    op.create_check_constraint('ck_order_payment_mode', 'orders', "payment_mode IN ('nbfc','self')")


def downgrade() -> None:
    op.drop_constraint('ck_order_payment_mode', 'orders')
    op.drop_constraint('ck_deal_payment_mode', 'deals')
    op.drop_constraint('ck_org_pay_terms', 'organisations')
    for c in ('paid_on', 'proof', 'reported_by', 'source'):
        op.drop_column('payments', c)
    for c in ('buyer_paid_at', 'pay_reminded_at', 'pay_due_at'):
        op.drop_column('orders', c)
    for t in ('orders', 'deals'):
        for c in ('credit_days', 'pay_terms', 'payment_mode'):
            op.drop_column(t, c)
    op.drop_column('quotes', 'pay_terms')
    op.drop_column('organisations', 'default_credit_days')
    op.drop_column('organisations', 'default_pay_terms')
