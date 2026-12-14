"""系统管理的配置写入和审计在同一事务内完成。"""

import json
import re
from fastapi import Request, APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, DataError
from .db import get_db
from .models import User
from .main import active_session, user_management_admin
from .access import rows, Access
from .access_schema import ACTIONS

router = APIRouter(prefix="/api/system")
FIELDS = {
    "roles": "name position enabled note scope shared_reports",
    "menus": "name parent page icon hidden enabled position note",
    "departments": "name parent enabled position note leader",
    "permissions": "name enabled note",
}
LINKS = {"permissions": "permission", "departments": "department", "menus": "menu"}


def audit(db, actor, module, target, action, before=None, after=None):
    db.execute(
        text("""INSERT INTO permission_audit_logs(actor,module,target,action,changes)
        VALUES(:a,:m,:t,:op,cast(:c as jsonb))"""),
        dict(
            a=actor.username,
            m=module,
            t=str(target),
            op=action,
            c=json.dumps(
                dict(before=before, after=after), ensure_ascii=False, default=str
            ),
        ),
    )


def check(ok, message="无权修改此配置", status=403):
    if not ok:
        raise HTTPException(status, message)


def validate_user(db, actor, user, values):
    access = actor.access
    if user:
        check(access.allows("users:view", user))
        check(access.allows(access.current, user))
        if "super" in user.roles:
            check(access.root)
            check(
                values.get("username", "admin").lower() == "admin"
                and "super" in values.get("roles", user.roles)
                and values.get("is_active", True)
                and values.get("status", "正常") == "正常",
                "不能修改超级管理员身份、停用或锁定 admin",
                409,
            )
        elif not access.root:
            target = Access(db, user)
            # 管理非本人账号时不能通过重置密码或解锁取得更高权限。
            check(
                all(
                    access.grants[k] >= s or "*" in access.grants[k]
                    for k, s in target.grants.items()
                )
            )
    if not user or "department" in values:
        dep = values.get("department", "beijing")
        check(
            db.scalar(
                text("SELECT enabled FROM departments WHERE code=:d"), dict(d=dep)
            ),
            "部门不存在或已停用",
            422,
        )
        check(
            access.root
            or "*" in access.grants[access.current]
            or dep in access.grants[access.current]
        )
        if user and dep != user.department:
            check(access.root or actor.id != user.id)
    if "roles" in values:
        roles = set(values["roles"])
        check(
            roles
            and roles <= set(db.scalars(text("SELECT code FROM roles WHERE enabled"))),
            "角色无效或已停用",
            422,
        )
        if user and roles == set(user.roles):
            return
        access.require("users:assign")
        check("super" not in roles or user and "super" in user.roles)
        if not access.root:
            check(not user or actor.id != user.id or roles <= set(user.roles))
            if user:
                check(access.allows("users:assign", user))
            # 被授予的角色必须处于操作者的授权范围内。
            for role in roles - set(actor.roles):
                entries = rows(
                    db,
                    """SELECT r.scope,r.shared_reports,p.permission FROM roles r JOIN role_permissions p ON p.role=r.code WHERE r.code=:role""",
                    role=role,
                )
                check(
                    all(
                        access.can(r["permission"])
                        and (
                            "*" in access.grants[r["permission"]]
                            or r["scope"] == "self"
                            and "@" in access.grants[r["permission"]]
                            and not r["shared_reports"]
                        )
                        for r in entries
                    )
                )


def records(db, module):
    check(module in FIELDS, "未知模块", 404)
    result = rows(
        db,
        f"SELECT * FROM {module} ORDER BY "
        + ("menu,code" if module == "permissions" else "position,code"),
    )
    if module == "roles":
        for role in result:
            for table, col in LINKS.items():
                role[table] = list(
                    db.scalars(
                        text(
                            f"SELECT {col} FROM role_{table} WHERE role=:r ORDER BY 1"
                        ),
                        dict(r=role["code"]),
                    )
                )
    return result


@router.get("/users/{user_id}/access")
def preview(user_id: int, auth=Depends(active_session), db=Depends(get_db)):
    actor = auth[0]
    target = db.get(User, user_id)
    check(
        target and not target.is_deleted and actor.access.allows("users:view", target)
    )
    access = Access(db, target)
    return {
        "superuser": access.root,
        "permissions": [
            p["name"] for p in records(db, "permissions") if access.can(p["code"])
        ],
    }


@router.get("/{module}")
def listing(module: str, auth=Depends(active_session), db=Depends(get_db)):
    actor = auth[0]
    actor.access.require(module + ":view")
    result = {}
    if module == "users":
        result["roles"] = rows(
            db, "SELECT code,name,enabled FROM roles ORDER BY position,code"
        )
        result["departments"] = records(db, "departments")
    else:
        result[module] = records(db, module)
    if module == "roles":
        for key in LINKS:
            result[key] = records(db, key)
    if module in ("departments", "roles"):
        result["people"] = (
            rows(
                db,
                """SELECT u.id,u.display_name,u.username, array_agg(r.role) roles FROM users u
            JOIN user_roles r ON u.id=r.user_id WHERE NOT u.is_deleted GROUP BY u.id ORDER BY u.id""",
            )
            if actor.access.root
            else []
        )
    if actor.access.can(module + ":audit"):
        result["logs"] = (
            rows(
                db,
                "SELECT * FROM permission_audit_logs WHERE module=:m ORDER BY id DESC LIMIT 100",
                m=module,
            )
            if actor.access.root or "*" in actor.access.grants[module + ":audit"]
            else []
        )
    return result


@router.put("/{module}/{code}")
@router.delete("/{module}/{code}")
def change(
    module: str,
    code: str,
    request: Request,
    data: dict | None = None,
    actor=Depends(user_management_admin),
    db=Depends(get_db),
):
    check(module in FIELDS, "未知模块", 404)
    old = next((x for x in records(db, module) if x["code"] == code), None)
    action = "delete" if request.method == "DELETE" else "update" if old else "create"
    access = actor.access
    access.require(module + ":" + action)
    check(
        code != "super"
        and (access.root or module != "roles" or code not in actor.roles)
    )
    check(
        old or re.fullmatch("[a-z][a-z0-9_-]{0,47}", code),
        "编码请使用小写字母开头的英文、数字、短横线或下划线",
        422,
    )
    try:
        if action == "delete":
            check(
                old and not old.get("builtin") and code != "beijing",
                "内置项不能删除",
                409,
            )
            db.execute(text(f"DELETE FROM {module} WHERE code=:c"), dict(c=code))
            new = None
        else:
            check(
                data
                and isinstance(data.get("name"), str)
                and 0 < len(data["name"].strip()) <= 80,
                "名称必填，最长80字",
                422,
            )
            if old:
                data = {**old, **data}
            for field in ("permissions", "departments", "menus"):
                if module == "roles" and field in data:
                    check(
                        isinstance(data[field], list)
                        and all(isinstance(v, str) for v in data[field]),
                        "授权数据无效",
                        422,
                    )
            for field in ("enabled", "hidden", "shared_reports"):
                check(field not in data or type(data[field]) is bool, "状态无效", 422)
            for field in ("parent", "page", "icon", "note"):
                check(
                    data.get(field) is None or isinstance(data[field], str),
                    "字段类型错误",
                    422,
                )
            check(type(data.get("position", 0)) is int, "排序必须为整数", 422)
            values = {k: data[k] for k in FIELDS[module].split() if k in data}
            if module == "permissions" and not access.root:
                check(values["enabled"] == old["enabled"] or access.can(code))
            if module in ("menus", "departments"):
                tree = {x["code"]: x for x in records(db, module)}
                parent = values.get("parent")
                seen = {code}
                while parent:
                    check(
                        parent in tree
                        and parent not in seen
                        and not tree[parent].get("page"),
                        "上级无效或存在循环引用",
                        422,
                    )
                    seen.add(parent)
                    parent = tree[parent]["parent"]
                if module == "menus":
                    page = values.get("page")
                    check(not page or page in ACTIONS, "页面尚未注册", 422)
                    check(not old or old["page"] == page, "已注册的页面不可替换", 409)
                    check(not page or old or code not in ACTIONS, "编码已保留", 409)
                    if code == "system" or page in (
                        "menus",
                        "roles",
                        "permissions",
                        "users",
                        "departments",
                    ):
                        check(
                            all(
                                tree[k]["enabled"] and not tree[k]["hidden"]
                                for k in seen - {code}
                            ),
                            "管理页面的上级必须可见",
                            409,
                        )
                        check(
                            values.get("enabled", True) and not values.get("hidden"),
                            "请保留系统管理入口",
                            409,
                        )
                    if values.get("hidden") or not values.get("enabled", True):
                        check(
                            not any(
                                m["parent"] == code
                                and m["page"]
                                in (
                                    "menus",
                                    "roles",
                                    "permissions",
                                    "users",
                                    "departments",
                                )
                                for m in tree.values()
                            ),
                            "请保留管理页面入口",
                            409,
                        )
                    check(
                        len(seen) <= 2
                        and not (
                            len(seen) > 1
                            and any(m["parent"] == code for m in tree.values())
                        ),
                        "导航最多支持两级",
                        422,
                    )
                if code == "beijing":
                    check(values.get("enabled", True), "默认部门不可停用", 409)
            if module == "roles":
                check(
                    values.get("scope") in ("self", "dept", "tree", "selected", "all"),
                    "请选择数据范围",
                    422,
                )
                if (
                    not old
                    or any(sorted(data.get(k, [])) != sorted(old[k]) for k in LINKS)
                    or values["scope"] != old["scope"]
                    or values.get("shared_reports", False) != old["shared_reports"]
                ):
                    access.require("roles:grant")
                if not access.root:
                    check(not old or not old["builtin"])
                    check(not values.get("shared_reports"))
                    check(
                        values["scope"] == "self"
                        and all(access.can(k) for k in data.get("permissions", []))
                    )
                    check(not old or all(access.can(k) for k in old["permissions"]))
                check(
                    values["scope"] != "selected" or data.get("departments"),
                    "请选择部门",
                    422,
                )
            if old:
                sets = ",".join(f"{k}=:{k}" for k in values)
                db.execute(
                    text(f"UPDATE {module} SET {sets} WHERE code=:code"),
                    dict(code=code, **values),
                )
            else:
                db.execute(
                    text(
                        f"INSERT INTO {module}(code,{','.join(values)}) VALUES (:code,{','.join(':' + k for k in values)})"
                    ),
                    dict(code=code, **values),
                )
            if module == "roles":
                perms = set(data.get("permissions", []))
                pages = {p.split(":")[0] for p in perms}
                check(
                    all(p + ":view" in perms for p in pages),
                    "请同时授权对应页面的查看权限",
                    422,
                )
                for key, col in LINKS.items():
                    db.execute(
                        text(f"DELETE FROM role_{key} WHERE role=:r"), dict(r=code)
                    )
                    for value in pages if key == "menus" else set(data.get(key, [])):
                        db.execute(
                            text(f"INSERT INTO role_{key}(role,{col}) VALUES (:r,:v)"),
                            dict(r=code, v=value),
                        )
            new = next(x for x in records(db, module) if x["code"] == code)
        audit(db, actor, module, code, action, old, new)
        db.commit()
    except DataError:
        db.rollback()
        raise HTTPException(422, "字段格式或数值无效")
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "名称重复或仍有关联数据，请先解除关联")
    return {"ok": True}
