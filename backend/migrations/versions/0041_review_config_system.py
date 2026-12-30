"""将审查配置移入系统管理，并仅保留给管理员角色。"""

from alembic import op

revision = "0041_review_config_system"
down_revision = "0040_plan_versions"


def upgrade():
    op.execute(
        """
        UPDATE menus
        SET parent='system',
            position=(SELECT COALESCE(MAX(position), 0) + 1 FROM menus WHERE parent='system')
        WHERE code='review-config'
        """
    )
    op.execute(
        """
        DELETE FROM role_permissions
        WHERE role NOT IN ('super', 'admin')
          AND permission IN (SELECT code FROM permissions WHERE menu='review-config')
        """
    )
    op.execute(
        "DELETE FROM role_menus WHERE role NOT IN ('super', 'admin') AND menu='review-config'"
    )
    op.execute(
        """
        INSERT INTO role_permissions(role, permission)
        SELECT 'admin', code FROM permissions WHERE menu='review-config'
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO role_menus(role, menu) VALUES ('admin', 'review-config')
        ON CONFLICT DO NOTHING
        """
    )


def downgrade():
    op.execute(
        """
        UPDATE menus
        SET parent='ops',
            position=(SELECT COALESCE(MAX(position), 0) + 1 FROM menus WHERE parent='ops')
        WHERE code='review-config'
        """
    )
