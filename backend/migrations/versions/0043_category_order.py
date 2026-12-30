"""任务类型支持拖拽排序，记录展示顺序。"""

import sqlalchemy as sa
from alembic import op

revision = "0043_category_order"
down_revision = "0042_public_task_types"


def upgrade():
    conn = op.get_bind()
    columns = {column["name"] for column in sa.inspect(conn).get_columns("categories")}
    if "position" not in columns:
        op.add_column(
            "categories",
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        )
        op.execute(
            """
            WITH ranked AS (
                SELECT id, row_number() OVER (
                    PARTITION BY is_public, user_id ORDER BY name, id
                ) - 1 AS position
                FROM categories
            )
            UPDATE categories c SET position = ranked.position
            FROM ranked WHERE c.id = ranked.id
            """
        )


def downgrade():
    conn = op.get_bind()
    columns = {column["name"] for column in sa.inspect(conn).get_columns("categories")}
    if "position" in columns:
        op.drop_column("categories", "position")
