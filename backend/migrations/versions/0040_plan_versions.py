"""记录计划内登记的版本，允许取消计划仅保留版本快照。"""
from alembic import op
import sqlalchemy as sa

revision = "0040_plan_versions"
down_revision = "0039_access"


def upgrade():
    op.add_column("deployment_versions", sa.Column("created_with_plan", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column("deployment_plans", "version_id", nullable=True)
    op.create_check_constraint("ck_plan_version", "deployment_plans", "version_id IS NOT NULL OR status = 'cancelled'")


def downgrade():
    # 已清理的版本可能已重新登记，禁止将取消记录错误关联到新版本。
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM deployment_plans WHERE version_id IS NULL)")):
        raise RuntimeError("存在仅保留版本快照的取消计划，需先恢复关联")
    op.drop_constraint("ck_plan_version", "deployment_plans")
    op.alter_column("deployment_plans", "version_id", nullable=False)
    op.drop_column("deployment_versions", "created_with_plan")
