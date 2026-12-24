"""Add user-scoped Subagent V2 definitions and session relations.

Revision ID: d9f2a1c4e5b7
Revises: c7a1e5d9f3b2
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision: str = 'd9f2a1c4e5b7'
down_revision: str = 'c7a1e5d9f3b2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'subagent_v2',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('model_id', sa.Text(), nullable=False),
        sa.Column('folder_id', sa.Text(), nullable=False),
        sa.Column('allowed_folder_ids', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_subagent_v2_user_id', 'subagent_v2', ['user_id'])
    op.create_index('ix_subagent_v2_user_folder', 'subagent_v2', ['user_id', 'folder_id'])

    op.create_table(
        'subagent_v2_session',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('agent_id', sa.Text(), nullable=False),
        sa.Column('agent_name', sa.Text(), nullable=True),
        sa.Column('chat_id', sa.Text(), nullable=False),
        sa.Column('source_folder_id', sa.Text(), nullable=True),
        sa.Column('source_folder_name', sa.Text(), nullable=True),
        sa.Column('source_folder_icon', sa.Text(), nullable=True),
        sa.Column('source_chat_id', sa.Text(), nullable=True),
        sa.Column('source_model_id', sa.Text(), nullable=True),
        sa.Column('target_folder_id', sa.Text(), nullable=True),
        sa.Column('call_chain', sa.JSON(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_subagent_v2_session_chat_id', 'subagent_v2_session', ['chat_id'], unique=True)
    op.create_index(
        'ix_subagent_v2_session_user_source_agent',
        'subagent_v2_session',
        ['user_id', 'source_folder_id', 'agent_id'],
    )
    op.create_index('ix_subagent_v2_session_user_agent', 'subagent_v2_session', ['user_id', 'agent_id'])
    op.create_index('ix_subagent_v2_session_user_target', 'subagent_v2_session', ['user_id', 'target_folder_id'])


def downgrade() -> None:
    op.drop_index('ix_subagent_v2_session_user_target', table_name='subagent_v2_session')
    op.drop_index('ix_subagent_v2_session_user_agent', table_name='subagent_v2_session')
    op.drop_index('ix_subagent_v2_session_user_source_agent', table_name='subagent_v2_session')
    op.drop_index('ix_subagent_v2_session_chat_id', table_name='subagent_v2_session')
    op.drop_table('subagent_v2_session')
    op.drop_index('ix_subagent_v2_user_folder', table_name='subagent_v2')
    op.drop_index('ix_subagent_v2_user_id', table_name='subagent_v2')
    op.drop_table('subagent_v2')
