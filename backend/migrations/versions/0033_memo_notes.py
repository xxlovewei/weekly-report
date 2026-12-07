"""增加仅本人可见的备忘标签。"""
from alembic import op
from app.models import MemoNote

revision = "0033_memo_notes"
down_revision = "0032_review_branch_filters"
branch_labels = None
depends_on = None


def upgrade():
    MemoNote.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.execute("DELETE FROM notifications WHERE kind = '备忘提醒'")
    MemoNote.__table__.drop(op.get_bind())
