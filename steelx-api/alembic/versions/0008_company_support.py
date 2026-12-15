"""Help & support: tickets raised by company users (questions, problems, profile change requests) and the
message thread with Steel Exchange. Messages are append-only. Both tables are company-scoped by RLS.

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'support_tickets',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('ticket_no', sa.String(16), nullable=False, unique=True),
        sa.Column('org_id', sa.UUID(), sa.ForeignKey('organisations.id'), nullable=False, index=True),
        sa.Column('raised_by', sa.UUID(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),  # question | problem | profile_change
        sa.Column('subject', sa.String(160), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),  # open | waiting_company | resolved | closed
        sa.Column('change', pg.JSONB()),  # requested profile change (items, minimum order, other)
        sa.Column('change_status', sa.String(16)),  # requested | applied | declined
        sa.Column('decided_by', sa.UUID()),
        sa.Column('decided_at', sa.DateTime(timezone=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_table(
        'support_messages',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('ticket_id', sa.UUID(), sa.ForeignKey('support_tickets.id'), nullable=False, index=True),
        sa.Column('side', sa.String(12), nullable=False),  # company | support
        sa.Column('by_user', sa.UUID()),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.execute("CREATE TRIGGER support_messages_append_only BEFORE UPDATE OR DELETE ON support_messages "
               "FOR EACH ROW EXECUTE FUNCTION steelx_block_modify()")
    for table, rule in (("support_tickets", "org_id = steelx_org()"),
                        ("support_messages", "EXISTS (SELECT 1 FROM support_tickets t WHERE t.id = support_messages.ticket_id)")):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_company ON {table} USING (steelx_org() IS NULL OR {rule}) WITH CHECK (steelx_org() IS NULL OR {rule})")


def downgrade() -> None:
    op.drop_table('support_messages')
    op.drop_table('support_tickets')
