"""为发版检查任务名称和关联周报明细保留完整的项目名称。"""
import sqlalchemy as sa
from alembic import op

revision = "0036_deployment_card_names"
down_revision = "0035_deployment_memo_attachments"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("board_tasks", "name", type_=sa.String(450))
    op.alter_column("tasks", "task_group", type_=sa.String(450))
    op.alter_column("task_plans", "task_group", type_=sa.String(450))


def downgrade():
    op.alter_column("task_plans", "task_group", type_=sa.String(200))
    op.alter_column("tasks", "task_group", type_=sa.String(200))
    op.alter_column("board_tasks", "name", type_=sa.String(200))
