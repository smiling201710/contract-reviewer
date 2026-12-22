"""Điều luật: ngày hết áp dụng, ngày đối chiếu nguồn chính thức, ghi chú sửa đổi

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20 14:10:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("law_articles", schema=None) as batch_op:
        batch_op.add_column(sa.Column("effective_to", sa.Date(), nullable=True))
        batch_op.add_column(sa.Column("checked_on", sa.Date(), nullable=True))
        batch_op.add_column(sa.Column("note", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("law_articles", schema=None) as batch_op:
        batch_op.drop_column("note")
        batch_op.drop_column("checked_on")
        batch_op.drop_column("effective_to")
