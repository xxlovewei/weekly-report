"""将审查项目的分支范围改为可选分支和可关闭的字符串排除列表。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0032_review_branch_filters"
down_revision = "0031_deployment_memo_deletion"
branch_labels = None
depends_on = None


def upgrade():
    # 存量项目统一从排除 / 开始。全新安装的初始迁移可能已按当前模型建表。
    for column in (
        sa.Column("branch_exclusions_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("excluded_branch_substrings", ARRAY(sa.Text()), nullable=False, server_default="{/}"),
        sa.Column("review_branches", ARRAY(sa.Text()), nullable=False, server_default="{}"),
    ):
        op.add_column("review_projects", column, if_not_exists=True)
    op.drop_column("review_projects", "skip_slash_branches", if_exists=True)


def downgrade():
    op.add_column("review_projects", sa.Column("skip_slash_branches", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.execute("UPDATE review_projects SET skip_slash_branches = branch_exclusions_enabled AND '/' = ANY(excluded_branch_substrings)")
    for column in ("review_branches", "excluded_branch_substrings", "branch_exclusions_enabled"):
        op.drop_column("review_projects", column)
