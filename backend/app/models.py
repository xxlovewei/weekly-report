from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Table, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy import event
from . import access_schema
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(Text)
    department: Mapped[str] = mapped_column(Text, server_default="beijing")
    business_member: Mapped[bool] = mapped_column(Boolean, server_default="true")
    assignments: Mapped[list["UserRoleLink"]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def roles(self):
        return sorted(link.role for link in self.assignments)

    @roles.setter
    def roles(self, values):
        self.assignments = [UserRoleLink(role=r) for r in values]
        if self.business_member is None:
            self.business_member = "user" in values

    def has_role(self, role):
        return role in self.roles or (role == "admin" and "super" in self.roles)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(16), default="正常", server_default="正常")
    failed_login_times: Mapped[list[float]] = mapped_column(JSON, default=list, server_default="[]")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)

class UserRoleLink(Base):
    __tablename__ = "user_roles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)


# 首装和隔离测试与存量库升级复用同一套授权目录。
@event.listens_for(Base.metadata, "after_create")
def install_access(metadata, connection, **kw):
    if not connection.dialect.has_table(connection, "roles"):
        access_schema.install(connection)


@event.listens_for(Base.metadata, "before_drop")
def drop_access(metadata, connection, **kw):
    if connection.dialect.has_table(connection, "roles"):
        connection.exec_driver_sql(access_schema.DROP)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class ScheduledTask(Base):
    __tablename__ = "scheduled_tasks"
    __table_args__ = (
        CheckConstraint("interval_minutes BETWEEN 1 AND 1440", name="ck_scheduled_tasks_interval"),
    )
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    interval_minutes: Mapped[int] = mapped_column(Integer)

DEFAULT_PUBLIC_CATEGORIES = ("开发相关", "改bug", "联调联试", "数据处理", "运维相关", "开会", "其他", "发版检查")


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        Index("uq_categories_public_name", "name", unique=True, postgresql_where=text("is_public")),
        Index("uq_categories_personal_name", "user_id", "name", unique=True, postgresql_where=text("NOT is_public")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


@event.listens_for(Category.__table__, "after_create")
def seed_public_categories(target, connection, **kw):
    connection.execute(
        target.insert(),
        [{"user_id": None, "name": name, "is_public": True, "position": index}
         for index, name in enumerate(DEFAULT_PUBLIC_CATEGORIES)],
    )

class Week(Base):
    __tablename__ = "weeks"
    __table_args__ = (UniqueConstraint("user_id", "start_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    tasks: Mapped[list["Task"]] = relationship(back_populates="week", order_by="Task.position", cascade="all, delete-orphan")

class TaskFields:
    position: Mapped[int] = mapped_column(Integer)
    category_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    task_group: Mapped[str] = mapped_column(String(450), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(4), nullable=True)
    work_days: Mapped[list[int]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")

class TaskPlan(TaskFields, Base):
    __tablename__ = "task_plans"
    __table_args__ = {"comment": "任务计划表"}
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("weeks.id", ondelete="CASCADE"), index=True)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    board_task_id: Mapped[int | None] = mapped_column(ForeignKey("board_tasks.id", ondelete="SET NULL"), index=True)

class Task(TaskFields, Base):
    __tablename__ = "tasks"
    __table_args__ = {"comment": "任务明细表"}
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("weeks.id", ondelete="CASCADE"), index=True)
    meeting_task_id: Mapped[int | None] = mapped_column(ForeignKey("meeting_tasks.id", name="fk_tasks_meeting_task", ondelete="RESTRICT"), nullable=True, index=True)
    meeting_task: Mapped["MeetingTask | None"] = relationship(back_populates="linked_tasks")
    # 保存转交时的姓名，之后账号更名也能保留来源。
    transferred_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    week: Mapped[Week] = relationship(back_populates="tasks")

class BoardTask(Base):
    __tablename__ = "board_tasks"
    __table_args__ = (
        CheckConstraint("state IN ('inbox', 'in_progress', 'done')", name="ck_board_task_state"),
        CheckConstraint("priority IN ('高', '中', '低')", name="ck_board_task_priority"),
        UniqueConstraint("meeting_task_id", "user_id", name="uq_board_meeting_assignee"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(450))
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    category_name: Mapped[str] = mapped_column(String(100))
    priority: Mapped[str] = mapped_column(String(4))
    state: Mapped[str] = mapped_column(String(16), default="inbox")
    completed_week: Mapped[date | None] = mapped_column(Date)
    pending_status: Mapped[str | None] = mapped_column(String(16))
    estimated_days: Mapped[Decimal | None] = mapped_column(Numeric)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int] = mapped_column(BigInteger, default=0)
    meeting_task_id: Mapped[int | None] = mapped_column(ForeignKey("meeting_tasks.id", ondelete="CASCADE"))
    meeting_task: Mapped["MeetingTask | None"] = relationship(back_populates="assignments")
    assignment_status: Mapped[str | None] = mapped_column(String(16))
    transferred_by: Mapped[str | None] = mapped_column(String(120))
    review_issue: Mapped["ReviewIssue | None"] = relationship(back_populates="board_task")
    # 转交的明细暂存在任务箱，首次加入本周工作时恢复。
    handoff: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class BoardTaskDetail(Base):
    """保留同一卡片跨周的明细关联，每周最多一条。"""
    __tablename__ = "board_task_details"
    __table_args__ = (UniqueConstraint("board_task_id", "week_id"),)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    board_task_id: Mapped[int] = mapped_column(ForeignKey("board_tasks.id", ondelete="CASCADE"))
    week_id: Mapped[int] = mapped_column(ForeignKey("weeks.id", ondelete="CASCADE"))


class Idempotency(Base):
    __tablename__ = "idempotency"
    __table_args__ = (UniqueConstraint("user_id", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    key: Mapped[str] = mapped_column(String(100))
    operation: Mapped[str] = mapped_column(String(100))
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

meeting_updaters = Table(
    "meeting_updaters", Base.metadata,
    Column("meeting_id", ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id"), primary_key=True),
)

class Meeting(Base):
    __tablename__ = "meetings"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    meeting_date: Mapped[date] = mapped_column(Date, index=True)
    meeting_type: Mapped[str] = mapped_column(String(100))
    content: Mapped[str] = mapped_column(Text)
    creator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_meetings_creator_id"), nullable=True)
    creator: Mapped[User | None] = relationship(lazy="joined")
    updaters: Mapped[list[User]] = relationship(secondary=meeting_updaters, order_by=User.id, lazy="selectin")
    needs_follow_up: Mapped[bool] = mapped_column(Boolean, default=False)
    tasks: Mapped[list["MeetingTask"]] = relationship(back_populates="meeting", order_by="MeetingTask.position", cascade="all, delete-orphan")

class MeetingTask(Base):
    __tablename__ = "meeting_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    meeting: Mapped[Meeting] = relationship(back_populates="tasks")

    assignments: Mapped[list[BoardTask]] = relationship(back_populates="meeting_task", order_by=BoardTask.id, passive_deletes=True)
    linked_tasks: Mapped[list["Task"]] = relationship(back_populates="meeting_task", order_by="Task.id")


class ReleaseRecord(Base):
    """按版本保留生产发版内容，重复启动不覆盖历史记录。"""
    __tablename__ = "release_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(40), unique=True)
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewProject(Base):
    __tablename__ = "review_projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(250))
    alias: Mapped[str] = mapped_column(String(250))
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    visibility: Mapped[str] = mapped_column(String(16))
    owner: Mapped[str] = mapped_column(String(250))
    gitlab_url: Mapped[str | None] = mapped_column(String(1000))
    gitlab_id: Mapped[int | None] = mapped_column(Integer)
    # 排除开关独立保存，临时关闭过滤后仍可恢复原有的字符串。
    branch_exclusions_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    excluded_branch_substrings: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{/}")
    review_branches: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    is_common: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # 停用配置后保留日报引用，重新添加同一项目时复用原 ID。
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 发版配置与审查范围独立保存
    development_branch: Mapped[str | None] = mapped_column(String(1000))
    release_branch: Mapped[str | None] = mapped_column(String(1000))
    deployment_level: Mapped[str | None] = mapped_column(String(16))
    deployment_network: Mapped[str | None] = mapped_column(String(16))


class ReviewRun(Base):
    __tablename__ = "review_runs"
    report_date: Mapped[date] = mapped_column(Date, primary_key=True)
    commit_date: Mapped[date] = mapped_column(Date)
    model: Mapped[str] = mapped_column(String(400))
    duration_seconds: Mapped[int] = mapped_column(Integer)
    projects: Mapped[list] = mapped_column(JSON)


class ReviewIssue(Base):
    __tablename__ = "review_issues"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_date: Mapped[date] = mapped_column(ForeignKey("review_runs.report_date"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("review_projects.id"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    author: Mapped[str] = mapped_column(String(250))
    title: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(16))
    details: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str | None] = mapped_column(String(16))
    notes: Mapped[str] = mapped_column(Text, default="")
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), unique=True)
    # 来源关联独立于周明细，移回任务箱后仍可打开审查问题。
    board_task_id: Mapped[int | None] = mapped_column(ForeignKey("board_tasks.id", ondelete="SET NULL"), unique=True)
    board_task: Mapped[BoardTask | None] = relationship(back_populates="review_issue")
    task_added: Mapped[bool] = mapped_column(Boolean, default=False)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("user_id", "event_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_key: Mapped[str | None] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(500))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    board_task_id: Mapped[int | None] = mapped_column(ForeignKey("board_tasks.id", ondelete="SET NULL"))
    review_date: Mapped[date | None] = mapped_column(Date)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    board_reminded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class MemoNote(Base):
    __tablename__ = "memo_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    content: Mapped[str] = mapped_column(Text)
    color: Mapped[str] = mapped_column(String(16))
    x: Mapped[float]
    y: Mapped[float]
    scale: Mapped[float]
    rotation: Mapped[float]
    remind_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoAction(Base):
    __tablename__ = "memo_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    undone: Mapped[bool] = mapped_column(Boolean, default=False)
    changes: Mapped[list] = mapped_column(JSON)
