"""Điều luật: ngày lời văn sửa đổi có hiệu lực

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22 15:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("law_articles", schema=None) as batch_op:
        batch_op.add_column(sa.Column("amended_from", sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("law_articles", schema=None) as batch_op:
        batch_op.drop_column("amended_from")
