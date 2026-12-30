"""权限目录与首装种子。菜单编码是稳定的前端路由名。"""

from sqlalchemy import text

MENUS = {
    "work": "本周工作",
    "task-board": "任务看板",
    "memos": "备忘提醒",
    "reports": "周报汇总",
    "categories": "任务类型",
    "meetings": "会议记录",
    "review-records": "审查记录",
    "deployments": "发版管理",
    "deployments-overview": "部署总览",
    "deployments-plans": "发版计划",
    "deployments-memos": "发版备忘",
    "ops": "运维管理",
    "scheduled-tasks": "定时任务",
    "system": "系统管理",
    "users": "用户管理",
    "departments": "部门管理",
    "menus": "菜单管理",
    "roles": "角色管理",
    "permissions": "权限管理",
    "review-config": "审查配置",
    "messages": "消息中心",
}
GROUPS = {
    "deployments": list(MENUS)[8:11],
    "ops": ["scheduled-tasks"],
    "system": ["users", "departments", "menus", "roles", "permissions", "review-config"],
}
LABELS = dict(
    view="查看",
    create="新增",
    update="编辑",
    delete="删除",
    assign="分配角色",
    reset="重置密码",
    grant="授权",
    audit="查看变更记录",
    history="修改历史周",
    transfer="转交",
    duplicate="复制",
    export="导出",
    status="变更状态",
    position="移动",
    schedule="排期",
    checklist="确认清单",
    confirm="确认发版",
    cancel="取消发版",
    complete="处理检查项",
    manage="管理他人记录",
    archive="归档",
    task="生成任务",
    all="查看所有人员消息",
    merge="合并分支",
    tag="创建标签",
    branch="创建分支",
    version="维护版本",
    refs="修改历史引用",
    config="配置发版分支",
    refresh="刷新清单",
    progress="更新进度",
    reminder="提醒",
    layout="调整布局",
    undo="撤销或重做",
)
CRUD = "create update delete"
ACTIONS = {
    "work": CRUD + " history transfer duplicate position",
    "task-board": CRUD + " transfer duplicate status position progress reminder",
    "reports": "export",
    "categories": CRUD,
    "meetings": CRUD,
    "memos": CRUD + " layout confirm undo",
    "review-records": "update task manage",
    "review-config": CRUD,
    "scheduled-tasks": "update",
    "deployments-overview": "version config branch tag merge",
    "deployments-plans": "create schedule checklist confirm cancel complete manage refs refresh",
    "deployments-memos": CRUD + " archive",
    "messages": "all update",
    "users": CRUD + " reset assign audit",
    "departments": CRUD + " audit",
    "roles": CRUD + " grant audit",
    "menus": CRUD + " audit",
    "permissions": "update audit",
}
SCHEMA = """
CREATE TABLE departments(code text primary key, name text not null, parent text references departments,
 enabled boolean default true not null, position int default 0, note text default '', leader int references users);
CREATE TABLE menus(code text primary key, name text not null, parent text references menus, page text,
 enabled boolean default true not null, position int default 0, note text default '', icon text default '',
 hidden boolean default false, builtin boolean default false);
CREATE TABLE roles(code text primary key, name text unique not null, scope text not null, shared_reports boolean not null default false, enabled boolean default true not null,
 position int default 0, note text default '', builtin boolean default false);
CREATE TABLE permissions(code text primary key, name text not null, menu text references menus,
 enabled boolean default true not null, note text default '');
ALTER TABLE user_roles ADD CONSTRAINT fk_role FOREIGN KEY(role) REFERENCES roles;
CREATE TABLE role_permissions(role text references roles on delete cascade, permission text references permissions, primary key(role,permission));
CREATE TABLE role_menus(role text references roles on delete cascade, menu text references menus, primary key(role,menu));
CREATE TABLE role_departments(role text references roles on delete cascade, department text references departments, primary key(role,department));
CREATE TABLE permission_audit_logs(id bigserial primary key, actor text not null, module text not null, target text not null,
 action text not null, changes jsonb not null, created_at timestamptz default now());
INSERT INTO departments(code,name) VALUES ('beijing','北京');
INSERT INTO roles(code,name,scope,builtin) VALUES ('super','超级管理员','all',true),('admin','管理员','all',true),('user','普通用户','self',true);
UPDATE roles SET shared_reports=true WHERE code='user';
ALTER TABLE users ADD CONSTRAINT fk_user_department FOREIGN KEY(department) REFERENCES departments;
CREATE INDEX ix_users_department ON users(department);
"""
DROP = """
ALTER TABLE users DROP CONSTRAINT IF EXISTS fk_user_department;
ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS fk_role;
DROP TABLE IF EXISTS role_departments,role_permissions,role_menus,permissions,roles,menus,departments,permission_audit_logs;
"""


def install(conn):
    conn.exec_driver_sql(SCHEMA)
    for i, (key, name) in enumerate(MENUS.items()):
        parent = next((p for p, children in GROUPS.items() if key in children), None)
        page = None if key in GROUPS else key
        conn.execute(
            text(
                "INSERT INTO menus(code,name,parent,page,position,builtin,hidden) VALUES (:k,:n,:p,:page,:i,true,:hidden)"
            ),
            dict(k=key, n=name, p=parent, page=page, i=i, hidden=key == "messages"),
        )
        if not page:
            continue
        for action in ["view", *ACTIONS[key].split()]:
            code = key + ":" + action
            conn.execute(
                text("INSERT INTO permissions(code,name,menu) VALUES (:k,:n,:m)"),
                dict(
                    k=code,
                    n=name
                    + " · "
                    + ("确认" if code == "memos:confirm" else LABELS[action]),
                    m=key,
                ),
            )
            # 旧管理员保留业务、用户管理与审查配置，其余系统配置仅初始授予超级管理员。
            for role in ("super", "admin", "user"):
                if role == "admin" and parent == "system" and key not in ("users", "review-config"):
                    continue
                if role == "user" and (
                    parent in ("system", "ops")
                    or action in ("history", "all", "manage")
                    or key == "deployments-overview"
                    and action != "view"
                    or key == "deployments-plans"
                    and action not in ("view", "complete")
                ):
                    continue
                conn.execute(
                    text("INSERT INTO role_permissions VALUES (:r,:c)"),
                    dict(r=role, c=code),
                )
                if action == "view":
                    conn.execute(
                        text("INSERT INTO role_menus VALUES (:r,:m)"),
                        dict(r=role, m=key),
                    )
