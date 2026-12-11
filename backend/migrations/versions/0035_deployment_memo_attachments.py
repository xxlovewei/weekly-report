"""保存发版备忘的附件。"""
import sqlalchemy as sa
from alembic import op

revision = "0035_deployment_memo_attachments"
down_revision = "0034_memo_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "deployment_memo_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("memo_id", sa.Integer(), sa.ForeignKey("deployment_memos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_deployment_memo_attachments_memo_id", "deployment_memo_attachments", ["memo_id"],
                    if_not_exists=True)


def downgrade():
    op.drop_table("deployment_memo_attachments")
