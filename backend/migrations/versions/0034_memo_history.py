"""记录个人备忘标签的撤销和重做历史。"""
from alembic import op
from app.models import MemoAction

revision = "0034_memo_history"
down_revision = "0033_memo_notes"
branch_labels = None
depends_on = None


def upgrade():
    MemoAction.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    MemoAction.__table__.drop(op.get_bind(), checkfirst=True)
