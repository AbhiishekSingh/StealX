"""Company self sign-up (D2): sign-up OTPs are marked with their purpose so they can never sign anyone in, and a
verified number gets a one-time sign-up token (stored hashed) that the submit step consumes.

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('otp_challenges', sa.Column('purpose', sa.String(12), nullable=False, server_default='login'))
    op.add_column('otp_challenges', sa.Column('signup_token_hash', sa.String(64)))
    op.add_column('otp_challenges', sa.Column('signup_used_at', sa.DateTime(timezone=True)))


def downgrade() -> None:
    for c in ('signup_used_at', 'signup_token_hash', 'purpose'):
        op.drop_column('otp_challenges', c)
