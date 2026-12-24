"""Add per-subagent tool feature switches.

Revision ID: e6b3c1d9f4a2
Revises: d9f2a1c4e5b7
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision: str = 'e6b3c1d9f4a2'
down_revision: str = 'd9f2a1c4e5b7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for column_name in (
        'web_search_enabled',
        'image_generation_enabled',
        'video_generation_enabled',
        'code_interpreter_enabled',
    ):
        op.add_column(
            'subagent_v2',
            sa.Column(column_name, sa.Boolean(), nullable=False, server_default='0'),
        )


def downgrade() -> None:
    for column_name in (
        'code_interpreter_enabled',
        'video_generation_enabled',
        'image_generation_enabled',
        'web_search_enabled',
    ):
        op.drop_column('subagent_v2', column_name)
