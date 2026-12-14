"""项目发版分支"""
import sqlalchemy as sa
from alembic import op

revision = "0038_release_branches"
down_revision = "0037_memo_updated_at"


def upgrade():
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("review_projects")}
    for name in ("development_branch", "release_branch"):
        if name not in columns:
            op.add_column("review_projects", sa.Column(name, sa.String(1000)))


def downgrade():
    op.drop_column("review_projects", "release_branch")
    op.drop_column("review_projects", "development_branch")
