"""公共任务类型入库，与个人任务类型分开维护。"""

import sqlalchemy as sa
from alembic import op

revision = "0042_public_task_types"
down_revision = "0041_review_config_system"

PUBLIC_TYPES = ("开发相关", "改bug", "联调联试", "数据处理", "运维相关", "开会", "其他", "发版检查")


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    columns = {column["name"]: column for column in inspector.get_columns("categories")}
    if "is_public" not in columns:
        op.add_column(
            "categories",
            sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if not columns["user_id"]["nullable"]:
        op.alter_column("categories", "user_id", existing_type=sa.Integer(), nullable=True)
    for constraint in inspector.get_unique_constraints("categories"):
        if constraint["name"] == "categories_user_id_name_key" or constraint["column_names"] == ["user_id", "name"]:
            op.drop_constraint(constraint["name"], "categories", type_="unique")
    indexes = {index["name"] for index in sa.inspect(conn).get_indexes("categories")}
    if "uq_categories_public_name" not in indexes:
        op.create_index(
            "uq_categories_public_name",
            "categories",
            ["name"],
            unique=True,
            postgresql_where=sa.text("is_public"),
        )
    if "uq_categories_personal_name" not in indexes:
        op.create_index(
            "uq_categories_personal_name",
            "categories",
            ["user_id", "name"],
            unique=True,
            postgresql_where=sa.text("NOT is_public"),
        )
    for name in PUBLIC_TYPES:
        op.execute(
            sa.text(
                """
                INSERT INTO categories (user_id, name, is_public)
                SELECT NULL, :name, true
                WHERE NOT EXISTS (
                    SELECT 1 FROM categories WHERE is_public AND name = :name
                )
                """
            ).bindparams(name=name)
        )


def downgrade():
    conn = op.get_bind()
    op.execute("DELETE FROM categories WHERE is_public")
    indexes = {index["name"] for index in sa.inspect(conn).get_indexes("categories")}
    for name in ("uq_categories_public_name", "uq_categories_personal_name"):
        if name in indexes:
            op.drop_index(name, table_name="categories")
    columns = {column["name"]: column for column in sa.inspect(conn).get_columns("categories")}
    if "is_public" in columns:
        op.drop_column("categories", "is_public")
    if columns["user_id"]["nullable"]:
        op.alter_column("categories", "user_id", existing_type=sa.Integer(), nullable=False)
    constraints = {constraint["name"] for constraint in sa.inspect(conn).get_unique_constraints("categories")}
    if "categories_user_id_name_key" not in constraints:
        op.create_unique_constraint("categories_user_id_name_key", "categories", ["user_id", "name"])
