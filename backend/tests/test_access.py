from importlib import import_module
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from .test_api import client, clean_db, engine


def test_upgrade_existing_roles(monkeypatch):
    migration = import_module("migrations.versions.0039_access")
    with engine.begin() as db:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(db)))
        migration.downgrade()
        db.execute(text("UPDATE users SET roles='{admin,user}' WHERE username='alice'"))
        migration.upgrade()
        migration.upgrade()
        assert db.execute(
            text("""SELECT username,department,business_member,array_agg(role ORDER BY role)
            FROM users JOIN user_roles ON id=user_id GROUP BY id ORDER BY username""")
        ).all() == [
            ("admin", "beijing", False, ["super"]),
            ("alice", "beijing", True, ["admin", "user"]),
            ("bob", "beijing", True, ["user"]),
        ]


def test_scope_and_revocation():
    admin = client("admin")
    users = {u["username"]: u["id"] for u in admin.get("/api/users").json()}
    alice, bob = users["alice"], users["bob"]

    def save(path, **data):
        r = admin.put("/api/system/" + path, json=data)
        assert r.status_code == 200, r.text

    save("departments/team", name="小组", parent="beijing")
    assert (
        admin.put(
            "/api/system/departments/beijing", json=dict(name="北京", parent="team")
        ).status_code
        == 422
    )
    assert (
        admin.patch(f"/api/users/{bob}", json=dict(department="team")).status_code
        == 200
    )
    save(
        "roles/reader",
        name="查阅",
        scope="tree",
        permissions=["work:view", "reports:view"],
    )
    save(
        "roles/editor",
        name="个人编辑",
        scope="self",
        permissions=["work:view", "work:update"],
    )
    assert (
        admin.patch(
            f"/api/users/{alice}", json=dict(roles=["reader", "editor"])
        ).status_code
        == 200
    )
    member = client("alice")
    me = member.get("/api/auth/me").json()["user"]
    assert me["business_member"] and set(me["pages"]) == {"work", "reports"}
    assert member.get("/api/users").status_code == 403
    ctx = member.get("/api/work-context").json()
    assert {x["id"] for x in ctx["members"]} == {alice, bob}
    assert ctx["editable"] == [alice]
    week = ctx["current_week"]
    assert member.get(f"/api/reports/{week}/users/{bob}").status_code == 200
    assert (
        member.patch(
            f"/api/weeks/{week}/tasks/1?revision=0&user_id={bob}", json={"notes": "x"}
        ).status_code
        == 403
    )
    save(
        "roles/reader",
        name="查阅",
        scope="dept",
        permissions=["work:view", "reports:view"],
    )
    assert member.get(f"/api/reports/{week}/users/{bob}").status_code == 404
    save(
        "roles/reader",
        name="查阅",
        scope="selected",
        departments=["team"],
        permissions=["reports:view"],
    )
    assert [u["id"] for u in member.get(f"/api/reports/{week}").json()] == [bob]
    save(
        "roles/reader",
        name="查阅",
        scope="all",
        permissions=["reports:view"],
        enabled=False,
    )
    assert member.get(f"/api/reports/{week}").status_code == 403
    assert admin.get("/api/system/roles").json()["logs"]
    assert admin.delete("/api/system/departments/team").status_code == 409


def test_protected_admin_and_menus():
    admin = client("admin")
    root, alice, *_ = admin.get("/api/users").json()
    assert (
        admin.patch(f"/api/users/{alice['id']}", json={"roles": ["super"]}).status_code
        == 403
    )
    assert (
        admin.patch(f"/api/users/{alice['id']}", json={"roles": ["admin"]}).status_code
        == 200
    )
    delegated = client("alice")
    assert (
        delegated.patch(f"/api/users/{root['id']}", json={"status": "锁定"}).status_code
        == 403
    )
    assert delegated.get("/api/system/roles").status_code == 403
    assert admin.put("/api/system/menus/new", json={"name": "日常"}).status_code == 200
    assert (
        admin.put(
            "/api/system/menus/work",
            json={"name": "工作", "page": "work", "parent": "new"},
        ).status_code
        == 200
    )
    assert "new" in [
        m["code"] for m in delegated.get("/api/auth/me").json()["user"]["navigation"]
    ]
    assert (
        admin.put(
            "/api/system/permissions/work:view",
            json={"name": "查看工作", "enabled": False},
        ).status_code
        == 200
    )
    assert delegated.get("/api/work-context").status_code == 403
