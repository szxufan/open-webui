"""Merge memory chat_id head with upstream migration head.

Revision ID: c7a1e5d9f3b2
Revises: a8c3e5f2d917, b2d4f6a8c1e3
Create Date: 2026-12-24 00:00:00

Local chat-scoped memory migration b2d4f6a8c1e3 and upstream's a8c3e5f2d917 both descend
from 3b7e1c9a5f20; join them so alembic has a single head. Schema changes are already
applied by each branch's own revisions.
"""

from alembic import op  # noqa: F401

revision: str = 'c7a1e5d9f3b2'
down_revision: tuple[str, str] = ('a8c3e5f2d917', 'b2d4f6a8c1e3')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
