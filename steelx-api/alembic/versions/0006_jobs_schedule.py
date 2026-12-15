"""Scheduled jobs: delivery-window reminder marker on orders; "admins alerted" marker on job runs.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('window_reminded_at', sa.DateTime(timezone=True)))
    op.add_column('job_runs', sa.Column('alerted', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column('job_runs', 'alerted')
    op.drop_column('orders', 'window_reminded_at')
