"""Add chat_id to memory.

Revision ID: b2d4f6a8c1e3
Revises: 3b7e1c9a5f20
Create Date: 2026-12-15 00:00:00

Chat-scoped long-term memory. Existing rows keep chat_id NULL: they stay account or folder memories.
"""

import sqlalchemy as sa
from alembic import op

revision: str = 'b2d4f6a8c1e3'
down_revision: str | None = '3b7e1c9a5f20'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('memory', sa.Column('chat_id', sa.Text(), nullable=True))
    op.create_index('ix_memory_user_id_chat_id', 'memory', ['user_id', 'chat_id'])


def downgrade() -> None:
    # Dropping this column would make private chat memories look like account memories to an older backend.
    chat_memories = op.get_bind().execute(sa.text('SELECT COUNT(*) FROM memory WHERE chat_id IS NOT NULL')).scalar()
    if chat_memories:
        raise RuntimeError('Cannot downgrade while chat-scoped memories exist; export and remove them first')
    op.drop_index('ix_memory_user_id_chat_id', table_name='memory')
    op.drop_column('memory', 'chat_id')
