"""统一路由授权。数据范围只合并授予同一个操作的角色。"""

from collections import defaultdict
from fastapi import HTTPException
from sqlalchemy import text, or_
from .models import User

RULES = {}


def bind(module, page, **actions):
    for action, names in actions.items():
        for name in names.split():
            RULES[module, name] = page + ":" + action


bind(
    "main",
    "users",
    view="list_users",
    create="create_user",
    update="edit_user",
    delete="delete_user",
    reset="reset_password",
)
bind(
    "main",
    "categories",
    view="categories",
    create="add_category",
    update="edit_category reorder_categories",
    delete="remove_category",
)
bind(
    "main",
    "work",
    view="get_week",
    create="add_task add_in_progress",
    transfer="transfer_task",
    position="reorder_tasks",
    update="edit_task",
    delete="remove_task",
    duplicate="duplicate_task carry_over",
)
bind(
    "task_plans",
    "work",
    create="add_plan copy_in_progress add_plan_from_board",
    position="reorder_plans",
    update="edit_plan",
    delete="delete_plan",
)
bind("main", "reports", view="report_tabs report_tasks")
bind(
    "main",
    "meetings",
    view="meeting_assignees list_meetings get_meeting",
    create="create_meeting",
    update="update_meeting",
    delete="delete_meeting",
)
bind(
    "memos",
    "memos",
    view="list_memos",
    undo="restore_history",
    create="create_memo",
    layout="arrange_memos",
    update="edit_memo",
    confirm="confirm_memo",
    delete="delete_memo",
)
bind("notifications", "messages", view="list_notifications", update="mark_read")
bind(
    "reviews",
    "review-config",
    view="project_branches gitlab_projects list_projects",
    update="select_projects edit_project set_project_common",
    create="add_project",
    delete="remove_project",
)
bind(
    "reviews",
    "review-records",
    view="report_day review_issue_detail",
    update="edit_issue",
    task="create_issue_task",
)
bind(
    "scheduled_tasks",
    "scheduled-tasks",
    view="list_scheduled_tasks",
    update="update_scheduled_task",
)
bind(
    "task_board",
    "task-board",
    view="list_cards get_latest_detail",
    reminder="acknowledge_reminder",
    create="add_card",
    update="edit_card",
    duplicate="duplicate_card",
    delete="delete_card",
    transfer="transfer_card",
    position="reorder_card",
    status="move_card",
    progress="update_progress",
)
bind(
    "deployments",
    "deployments-overview",
    view="overview branches tags list_versions release_config commit_messages",
    config="save_release_config",
    branch="create_branch",
    tag="ensure_release_tag create_tag",
    merge="merge_branches",
    version="add_version add_baseline_version add_baseline",
)
bind(
    "deployments",
    "deployments-plans",
    view="list_plans plan_details checklist_card_details download_checklist_attachment history_refs",
    create="create_plans",
    refs="update_history_refs",
    schedule="schedule_plan",
    refresh="refresh_checklist",
    checklist="confirm_checklist",
    complete="complete_item",
    confirm="confirm_success confirm_result",
    cancel="cancel_plan",
)
bind(
    "deployments",
    "deployments-memos",
    view="list_memos archive_options download_memo_attachment",
    archive="change_archive",
    create="create_memo",
    update="edit_memo",
    delete="delete_memo",
)


def rows(db, sql, **params):
    return [dict(r) for r in db.execute(text(sql), params).mappings()]


class Access:
    def __init__(self, db, user):
        self.user = user
        self.root = "super" in user.roles
        self.grants = defaultdict(set)
        self.menus = rows(db, "SELECT * FROM menus ORDER BY position,code")
        self.tree = {m["code"]: m for m in self.menus}
        self.departments = rows(db, "SELECT code,parent,enabled FROM departments")
        grants = rows(
            db,
            """SELECT r.code,r.scope,r.shared_reports,p.code AS permission,p.menu,
            ARRAY(SELECT department FROM role_departments WHERE role=r.code) AS selected
            FROM user_roles u JOIN roles r ON r.code=u.role JOIN role_permissions rp ON rp.role=r.code
            JOIN permissions p ON p.code=rp.permission JOIN role_menus m ON m.role=r.code AND m.menu=p.menu
            JOIN role_permissions v ON v.role=r.code AND v.permission=p.menu||chr(58)||'view'
            JOIN permissions vp ON vp.code=v.permission
            WHERE u.user_id=:uid AND r.enabled AND p.enabled AND vp.enabled""",
            uid=user.id,
        )
        enabled_pages = {
            m["page"] for m in self.menus if m["page"] and self.visible(m, "enabled")
        }
        for row in grants:
            code = row["permission"]
            if row["menu"] not in enabled_pages:
                continue
            scope = row["scope"]
            if (
                row["shared_reports"]
                and scope == "self"
                and code.startswith("reports:")
            ):
                scope = "all"  # 保留原全员周报汇总
            allowed = self.grants[code]
            if scope == "all":
                allowed.add("*")
            elif scope == "self":
                allowed.add("@")
            elif scope == "selected":
                allowed.update(row["selected"])
            else:
                allowed.add(user.department)
                if scope == "tree":
                    while True:
                        children = {
                            d["code"]
                            for d in self.departments
                            if d["parent"] in allowed
                        }
                        if children <= allowed:
                            break
                        allowed.update(children)
        self.page_menus = [
            m
            for m in self.menus
            if m["page"]
            and self.can(m["page"] + ":view")
            and self.visible(m, "enabled")
        ]
        self.pages = {m["page"] for m in self.page_menus}
        self.current = ""

    def visible(self, m, field):
        while m:
            if m[field] == (field == "hidden"):
                return False
            m = self.tree.get(m["parent"])
        return True

    def can(self, code):
        return self.root or bool(self.grants.get(code))

    def require(self, code):
        if not self.can(code):
            raise HTTPException(403, "没有此操作权限")

    def allows(self, code, other):
        if not other:
            return False
        scope = self.grants.get(code, set())
        return (
            self.root
            or "*" in scope
            or other.department in scope
            or ("@" in scope and self.user.id == other.id)
        )

    def condition(self, code):
        scope = self.grants.get(code, set())
        return (
            self.root
            or "*" in scope
            or or_(
                User.department.in_(scope),
                User.id == (self.user.id if "@" in scope else -1),
            )
        )

    def payload(self):
        visible = set()
        for m in self.page_menus:
            if self.visible(m, "hidden"):
                while m:
                    visible.add(m["code"])
                    m = self.tree.get(m["parent"])
        return dict(
            pages=sorted(self.pages),
            navigation=[m for m in self.menus if m["code"] in visible],
            permissions=sorted(k for k in self.grants if self.can(k)),
            superuser=self.root,
            delegated=[k for k, s in self.grants.items() if s - {"@"}],
        )

    def authorize(self, request):
        endpoint = request.scope.get("endpoint")
        if not endpoint:
            raise HTTPException(403, "无法识别操作")
        module, name = endpoint.__module__.split(".")[-1], endpoint.__name__
        if module == "management" or name in (
            "me",
            "logout",
            "change_password",
            "release_notes",
            "release_notes_history",
            "unread_count",
            "notification_stream",
        ):
            return
        code = RULES.get((module, name))
        if name == "work_context":
            code = request.query_params.get("section", "work") + ":view"
            if code not in ("work:view", "task-board:view", "deployments-memos:view"):
                raise HTTPException(403)
        if (
            name in ("report_tabs", "report_tasks")
            and request.query_params.get("export") == "1"
        ):
            code = "reports:export"
        if name == "calendar_marks":
            code = request.query_params.get("scope", "work") + ":view"
        if name == "list_transfer_recipients":
            code = (
                "work:transfer" if self.can("work:transfer") else "task-board:transfer"
            )
        if (
            name == "categories"
            and (request.query_params.get("user_id") or not self.can("categories:view"))
            and (self.can("work:view") or self.can("task-board:view"))
        ):
            code = "work:view" if self.can("work:view") else "task-board:view"
        if name in (
            "branches",
            "tags",
            "list_versions",
            "release_config",
            "commit_messages",
            "history_refs",
        ):
            code = next(
                (
                    p
                    for p in (
                        "deployments-overview:config",
                        "deployments-overview:version",
                        "deployments-plans:create",
                        "deployments-plans:schedule",
                        "deployments-plans:refs",
                    )
                    if self.can(p)
                ),
                "deployments-overview:config",
            )
        if name == "history_refs" and self.can("deployments-plans:refs"):
            code = "deployments-plans:refs"
        if name == "overview" and not self.can("deployments-overview:view"):
            code = (
                "deployments-plans:view"
                if self.can("deployments-plans:view")
                else "deployments-memos:view"
            )
        if not code:
            raise HTTPException(403, "接口尚未授权")
        self.require(code)
        if (
            code.split(":")[0]
            in ("work", "task-board", "deployments-memos", "memos", "categories")
            and not (
                request.query_params.get("user_id")
                and name
                in (
                    "edit_task",
                    "remove_task",
                    "list_cards",
                    "list_memos",
                    "get_week",
                    "get_latest_detail",
                    "categories",
                    "calendar_marks",
                )
            )
            and name not in ("work_context", "download_memo_attachment")
            and not self.allows(code, self.user)
        ):
            raise HTTPException(403, "不在授权数据范围内")
        self.current = code
