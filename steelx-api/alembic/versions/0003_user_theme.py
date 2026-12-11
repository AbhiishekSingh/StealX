"""Personal appearance setting (dark / light / follow device).

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('theme', sa.String(length=8), nullable=False, server_default='dark'))
    op.create_check_constraint('ck_users_theme', 'users', "theme in ('dark', 'light', 'system')")


def downgrade() -> None:
    op.drop_constraint('ck_users_theme', 'users', type_='check')
    op.drop_column('users', 'theme')
