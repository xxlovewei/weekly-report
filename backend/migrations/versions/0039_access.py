"""迁移用户、角色及业务成员身份，保留所有业务主键。"""

from alembic import op
import sqlalchemy as sa
from app.access_schema import install, DROP
from app.models import UserRoleLink

revision = "0039_access"
down_revision = "0038_release_branches"


def upgrade():
    conn = op.get_bind()
    if "roles" not in {c["name"] for c in sa.inspect(conn).get_columns("users")}:
        return
    if conn.scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM users) AND NOT EXISTS(SELECT FROM users WHERE username='admin' AND 'admin'=ANY(roles) AND NOT is_deleted AND is_active AND status='正常')"
        )
    ):
        raise RuntimeError("迁移前需要有效的 admin 管理员账号")
    op.add_column(
        "users",
        sa.Column("department", sa.Text(), nullable=False, server_default="beijing"),
    )
    op.add_column(
        "users",
        sa.Column(
            "business_member", sa.Boolean(), nullable=False, server_default="true"
        ),
    )
    UserRoleLink.__table__.create(conn, checkfirst=True)
    install(conn)
    op.execute("UPDATE users SET business_member = 'user'=ANY(roles)")
    op.execute("""INSERT INTO user_roles SELECT id, CASE WHEN username='admin' AND r='admin'
        THEN 'super' ELSE r END FROM users CROSS JOIN LATERAL unnest(roles) r""")
    op.drop_column("users", "roles")


def downgrade():
    conn = op.get_bind()
    if conn.scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM user_roles WHERE role NOT IN ('admin','super','user'))"
        )
    ):
        raise RuntimeError("请先处理自定义角色绑定")
    op.add_column(
        "users",
        sa.Column(
            "roles", sa.ARRAY(sa.String(16)), nullable=False, server_default="{user}"
        ),
    )
    op.execute("""UPDATE users SET roles=(SELECT array_agg(CASE WHEN role='super' THEN 'admin' ELSE role END ORDER BY role)
        FROM user_roles WHERE user_id=users.id)""")
    op.create_check_constraint(
        "ck_users_roles", "users", "roles IN ('{user}', '{admin}', '{admin,user}')"
    )
    conn.exec_driver_sql(DROP)
    op.drop_table("user_roles")
    op.drop_column("users", "department")
    op.drop_column("users", "business_member")
