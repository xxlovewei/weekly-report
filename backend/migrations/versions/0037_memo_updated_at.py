"""记录发版备忘的最近修改时间，历史记录保留空值。"""
import sqlalchemy as sa
from alembic import op

revision = "0037_memo_updated_at"
down_revision = "0036_deployment_card_names"
branch_labels = None
depends_on = None


def upgrade():
    # 空库安装时早期迁移会直接使用当前模型建表。
    op.add_column("deployment_memos", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True), if_not_exists=True)


def downgrade():
    op.drop_column("deployment_memos", "updated_at")
