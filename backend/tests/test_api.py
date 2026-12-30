import os
test_database_url = os.environ.get("TEST_DATABASE_URL", "")
if test_database_url != "postgresql+psycopg://postgres@127.0.0.1:25439/postgres" and "127.0.0.1:15433" not in test_database_url:
    raise RuntimeError("Set TEST_DATABASE_URL to the dedicated local test database on port 15433")
os.environ["DATABASE_URL"] = test_database_url
from datetime import date
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.db import Base, SessionLocal, engine
from app.main import app, hasher
from app.models import User
from app.scheduled_tasks import UNREAD_REMINDER, task_settings
from tests.credentials import credential_post, encrypted_body

PASSWORD = "correct-horse-123"

@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.add_all([
            User(username="admin", display_name="管理员", roles=["super"], password_hash=hasher.hash(PASSWORD)),
            User(username="alice", display_name="小王", roles=["user"], password_hash=hasher.hash(PASSWORD)),
            User(username="bob", display_name="小李", roles=["user"], password_hash=hasher.hash(PASSWORD)),
        ])
        db.commit()
    yield

def client(username):
    c = TestClient(app)
    result = credential_post(c, "/api/auth/login", {"username": username, "password": PASSWORD})
    assert result.status_code == 200, result.text
    c.headers["X-CSRF-Token"] = result.json()["csrf_token"]
    return c

def mutate(c, method, path, revision, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else None
    return c.request(method, f"{path}?revision={revision}", json=body, headers=headers)


def test_scheduled_task_settings_require_admin_and_persist():
    path = "/api/scheduled-tasks"
    task_path = f"{path}/{UNREAD_REMINDER}"
    operator = client("admin")
    member = client("alice")
    assert TestClient(app).get(path).status_code == 401
    assert member.get(path).status_code == 403
    default, = operator.get(path).json()
    assert default == {"key": UNREAD_REMINDER, "name": "未读消息提醒", "enabled": True, "interval_minutes": 5}
    settings = {"enabled": False, "interval_minutes": 17}
    assert member.put(task_path, json=settings).status_code == 403
    assert operator.put(task_path, json=settings, headers={"X-CSRF-Token": ""}).status_code == 403
    assert operator.put(f"{path}/unknown", json=settings).status_code == 404
    for interval in (0, 1441, 1.5, True, "5"):
        assert operator.put(task_path, json={**settings, "interval_minutes": interval}).status_code == 422
    assert operator.put(task_path, json=settings).json() == {**default, **settings}
    with SessionLocal() as db:
        assert task_settings(db, UNREAD_REMINDER).model_dump() == settings
    assert operator.get(path).json() == [{**default, **settings}]
    assert operator.put(task_path, json={"enabled": True, "interval_minutes": 1}).status_code == 200
    assert operator.get(path).json() == [{**default, "interval_minutes": 1}]

def test_credential_requests_require_valid_encryption():
    anon = TestClient(app)
    plain_login = {"username": "alice", "password": PASSWORD}
    assert anon.post("/api/auth/login", json=plain_login).status_code == 422
    encrypted = encrypted_body(anon, "/api/auth/login", plain_login)
    assert PASSWORD not in str(encrypted)
    assert anon.post("/api/auth/login", json={**encrypted, "data": encrypted["data"][:-4] + "AAAA"}).status_code == 422
    assert anon.post("/api/auth/login", json=encrypted).status_code == 200

    alice = client("alice")
    assert alice.post("/api/auth/password", json={"old_password": PASSWORD, "new_password": "another-secret"}).status_code == 422
    wrong_path = encrypted_body(alice, "/auth/login", {"old_password": PASSWORD, "new_password": "another-secret"})
    assert alice.post("/api/auth/password", json=wrong_path).status_code == 422
    admin = client("admin")
    assert admin.post("/api/users", json={"username": "new", "display_name": "新人", "password": PASSWORD}).status_code == 422
    assert admin.post("/api/users/2/password", json={"password": PASSWORD}).status_code == 422

def test_auth_roles_sessions_and_history(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    with TestClient(app) as anon:
        assert anon.get("/api/users").status_code == 401
        wrong = credential_post(anon, "/api/auth/login", {"username":"admin","password":"wrong"})
        assert wrong.status_code == 401 and wrong.json()["detail"] == "用户名或密码错误"
    alice = client("alice")
    admin = client("admin")
    assert alice.get("/api/users").status_code == 403
    assert alice.post("/api/categories", json={"name":"开发"}, headers={"X-CSRF-Token":"wrong"}).status_code == 403
    assert alice.post("/api/categories", json={"name":"开发"}).status_code == 201
    assert mutate(alice, "POST", "/api/weeks/2026-10-12/tasks", 0).status_code == 201
    users = admin.get("/api/users").json()
    alice_id = next(u["id"] for u in users if u["username"] == "alice")
    admin_id = next(u["id"] for u in users if u["username"] == "admin")
    assert admin.patch(f"/api/users/{admin_id}", json={"role":"user"}).status_code == 409
    assert admin.delete(f"/api/users/{admin_id}").status_code == 403
    assert admin.delete(f"/api/users/{alice_id}").status_code == 200
    assert all(u["id"] != alice_id for u in admin.get("/api/users").json())
    assert alice.get("/api/auth/me").status_code == 401
    assert admin.get("/api/reports/2026-10-12/users/2").json()["tasks"]
    assert any(u["is_deleted"] and u["id"] == alice_id for u in admin.get("/api/reports/2026-10-12").json())
    with SessionLocal() as db:
        deleted = db.get(User, alice_id)
        assert deleted is not None and deleted.is_deleted and deleted.is_active
    assert admin.patch(f"/api/users/{alice_id}", json={"is_active": True}).status_code == 404
    assert credential_post(admin, f"/api/users/{alice_id}/password", {"password": PASSWORD}).status_code == 404
    assert credential_post(TestClient(app), "/api/auth/login", {"username": "alice", "password": PASSWORD}).status_code == 401

def test_categories_snapshot_ownership_and_reset(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    alice = client("alice")
    bob = client("bob")
    admin = client("admin")
    cat = alice.post("/api/categories", json={"name":"开发"}).json()
    assert bob.patch(f"/api/categories/{cat['id']}", json={"name":"偷改"}).status_code == 404
    result = mutate(alice, "POST", "/api/weeks/2026-10-12/tasks", 0).json()
    task_id = result["tasks"][0]["id"]
    result = mutate(alice, "PATCH", f"/api/weeks/2026-10-12/tasks/{task_id}", 1, {"category_name":"开发"}).json()
    assert alice.patch(f"/api/categories/{cat['id']}", json={"name":"产品"}).status_code == 200
    assert alice.delete(f"/api/categories/{cat['id']}").status_code == 200
    assert alice.get("/api/weeks/2026-10-12").json()["tasks"][0]["category_name"] == "开发"
    assert bob.get("/api/weeks/2026-10-12").json()["tasks"] == []
    assert admin.patch(f"/api/weeks/2026-10-12/tasks/{task_id}?revision=0", json={"notes":"x"}).status_code == 404
    alice_id = next(u["id"] for u in admin.get("/api/users").json() if u["username"] == "alice")
    assert credential_post(admin, f"/api/users/{alice_id}/password", {"password":"new-secret-123"}).status_code == 200
    assert alice.get("/api/auth/me").status_code == 401
    assert credential_post(TestClient(app), "/api/auth/login", {"username":"alice","password":PASSWORD}).status_code == 401

def test_public_categories_admin_crud_and_readonly_for_users():
    admin = client("admin")
    alice = client("alice")
    bob = client("bob")
    seeded = {"开发相关", "改bug", "联调联试", "数据处理", "运维相关", "开会", "其他", "发版检查"}
    public = alice.get("/api/categories").json()
    assert seeded <= {c["name"] for c in public if c["is_public"]}
    assert alice.post("/api/categories", json={"name": "公共类型甲", "is_public": True}).status_code == 403
    created = admin.post("/api/categories", json={"name": "公共类型甲", "is_public": True})
    assert created.status_code == 201 and created.json()["is_public"] is True
    public_id = created.json()["id"]
    assert admin.post("/api/categories", json={"name": "公共类型甲", "is_public": True}).status_code == 409
    assert any(c["id"] == public_id for c in bob.get("/api/categories").json())
    assert alice.patch(f"/api/categories/{public_id}", json={"name": "被篡改"}).status_code == 403
    assert alice.delete(f"/api/categories/{public_id}").status_code == 403
    renamed = admin.patch(f"/api/categories/{public_id}", json={"name": "公共类型乙"})
    assert renamed.status_code == 200 and renamed.json() == {"id": public_id, "name": "公共类型乙", "is_public": True}
    assert admin.delete(f"/api/categories/{public_id}").status_code == 200
    assert all(c["id"] != public_id for c in bob.get("/api/categories").json())
    personal = alice.post("/api/categories", json={"name": "个人类型"}).json()
    assert personal["is_public"] is False
    assert all(c["id"] != personal["id"] for c in bob.get("/api/categories").json())
    assert any(c["id"] == personal["id"] for c in alice.get("/api/categories").json())

def test_category_order_and_reorder_permissions():
    admin, alice, bob = client("admin"), client("alice"), client("bob")
    public_ids = [item["id"] for item in alice.get("/api/categories").json() if item["is_public"]]
    reversed_ids = list(reversed(public_ids))
    assert alice.put("/api/categories/order", json={"ids": reversed_ids}).status_code == 403
    assert admin.put("/api/categories/order", json={"ids": reversed_ids}).status_code == 200
    assert [item["id"] for item in bob.get("/api/categories").json() if item["is_public"]] == reversed_ids
    assert admin.put("/api/categories/order", json={"ids": reversed_ids[:2]}).status_code == 409
    assert admin.put("/api/categories/order", json={"ids": [reversed_ids[0], reversed_ids[0]]}).status_code == 422
    first = alice.post("/api/categories", json={"name": "个人甲"}).json()
    second = alice.post("/api/categories", json={"name": "个人乙"}).json()
    personal_ids = [second["id"], first["id"]]
    assert bob.put("/api/categories/order", json={"ids": personal_ids}).status_code == 404
    assert alice.put("/api/categories/order", json={"ids": personal_ids}).status_code == 200
    mine = alice.get("/api/categories").json()
    assert [item["id"] for item in mine if not item["is_public"]] == personal_ids
    assert [item["id"] for item in mine if item["is_public"]] == reversed_ids
    third = alice.post("/api/categories", json={"name": "个人丙"}).json()
    assert [item["id"] for item in alice.get("/api/categories").json() if not item["is_public"]] == personal_ids + [third["id"]]

def test_task_order_copy_revision_and_idempotency(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-05"))
    alice = client("alice")
    week = "/api/weeks/2026-10-05"
    first = mutate(alice, "POST", f"{week}/tasks", 0, key="first").json()
    assert mutate(alice, "POST", f"{week}/tasks", 0, key="first").json() == first
    first_id = first["tasks"][0]["id"]
    assert mutate(alice, "POST", f"{week}/tasks", 0).status_code == 409
    changed = mutate(alice, "PATCH", f"{week}/tasks/{first_id}", 1, {"description":"准备上线", "work_days":[1,3], "status":"90%"}).json()
    assert mutate(alice, "PATCH", f"{week}/tasks/{first_id}", 2, {"work_days":[1,1]}).status_code == 422
    assert mutate(alice, "PATCH", f"{week}/tasks/{first_id}", 2, {"status":"100%"}).status_code == 422
    duplicate = mutate(alice, "POST", f"{week}/tasks/{first_id}/duplicate", 2, key="dup").json()
    assert [t["position"] for t in duplicate["tasks"]] == [1,2]
    assert duplicate["tasks"][1]["work_days"] == [1,3]
    assert mutate(alice, "POST", f"{week}/tasks/{first_id}/duplicate", 2, key="dup").json() == duplicate
    target = "/api/weeks/2026-10-12"
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 12))
    carried = mutate(alice, "POST", f"{target}/carry-over", 0, {"mode":"append"}, key="carry1").json()
    assert [task["board_task_id"] for task in carried["tasks"]] == [changed["tasks"][0]["board_task_id"]]
    assert all(t["work_days"] == [] for t in carried["tasks"])
    assert mutate(alice, "POST", f"{target}/carry-over", 0, {"mode":"append"}, key="carry1").json() == carried
    repeated = mutate(alice, "POST", f"{target}/carry-over", 1, {"mode":"overwrite"}).json()
    assert repeated["no_source"] and repeated["tasks"] == carried["tasks"]
    assert mutate(alice, "DELETE", f"{target}/tasks/{carried['tasks'][0]['id']}", 1).status_code == 409

def test_no_source_does_not_clear_and_blank_status_copies(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    alice = client("alice")
    target = "/api/weeks/2026-10-12"
    created = mutate(alice, "POST", f"{target}/tasks", 0).json()
    untouched = mutate(alice, "POST", f"{target}/carry-over", 1, {"mode":"overwrite"}).json()
    assert untouched["no_source"] is True and untouched["tasks"] == created["tasks"]
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 5))
    source = mutate(alice, "POST", "/api/weeks/2026-10-05/tasks", 0).json()
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 12))
    assert source["tasks"][0]["status"] is None
    copied = mutate(alice, "POST", f"{target}/carry-over", 1, {"mode":"append"}).json()
    assert len(copied["tasks"]) == 2
    assert copied["tasks"][1]["status"] is None

def test_reorder_tasks_persists_and_rejects_invalid_or_stale_orders(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    alice, bob = client("alice"), client("bob")
    week = "/api/weeks/2026-10-12"
    for revision in range(3):
        original = mutate(alice, "POST", f"{week}/tasks", revision).json()
    ids = [task["id"] for task in original["tasks"]]
    foreign = mutate(bob, "POST", f"{week}/tasks", 0).json()["tasks"][0]["id"]
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 19))
    other_week = mutate(alice, "POST", "/api/weeks/2026-10-19/tasks", 0).json()["tasks"][0]["id"]
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 12))
    endpoint = f"{week}/tasks/order"
    for invalid in [[], ids[:-1], [ids[0], ids[0], ids[2]], [*ids, foreign], [ids[0], ids[1], foreign], [ids[0], ids[1], other_week]]:
        assert mutate(alice, "PUT", endpoint, 3, {"task_ids": invalid}).status_code == 422
        assert alice.get(week).json() == original

    desired = [ids[2], ids[0], ids[1]]
    response = mutate(alice, "PUT", endpoint, 3, {"task_ids": desired})
    assert response.status_code == 200, response.text
    reordered = response.json()
    assert reordered["revision"] == 4
    assert [task["id"] for task in reordered["tasks"]] == desired
    assert [task["position"] for task in reordered["tasks"]] == [1, 2, 3]
    assert alice.get(week).json() == reordered
    assert client("admin").get(f"/api/reports/2026-10-12/users/2").json() == reordered
    assert mutate(alice, "PUT", endpoint, 3, {"task_ids": ids}).status_code == 409
    assert alice.get(week).json() == reordered
    assert mutate(bob, "PUT", endpoint, 1, {"task_ids": desired}).status_code == 422
    assert bob.get(week).json()["tasks"][0]["id"] == foreign
    assert alice.put(f"{endpoint}?revision=4", json={"task_ids": ids}, headers={"X-CSRF-Token": "wrong"}).status_code == 403

def test_all_statuses_user_edit_and_password_change(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    alice = client("alice")
    admin = client("admin")
    alice_id = next(u["id"] for u in admin.get("/api/users").json() if u["username"] == "alice")
    assert admin.patch(f"/api/users/{alice_id}", json={"username":"alice.renamed", "display_name":"新姓名"}).status_code == 200
    assert admin.patch(f"/api/users/{alice_id}", json={"username":"admin"}).status_code == 409
    current = mutate(alice, "POST", "/api/weeks/2026-10-12/tasks", 0).json()
    task_id = current["tasks"][0]["id"]
    for status in ["已完成", "90%", "80%", "70%", "60%", "50%", "40%", "30%", "20%", "10%", "5%", None]:
        current = mutate(alice, "PATCH", f"/api/weeks/2026-10-12/tasks/{task_id}", current["revision"], {"status": status}).json()
        assert current["tasks"][0]["status"] == status
    assert credential_post(alice, "/api/auth/password", {"old_password":PASSWORD, "new_password":"another-secret-123"}).status_code == 200
    assert alice.get("/api/auth/me").status_code == 401
    assert credential_post(TestClient(app), "/api/auth/login", {"username":"alice.renamed", "password":"another-secret-123"}).status_code == 200

def test_new_user_password_gate_and_six_character_limit():
    manager = client("admin")
    assert credential_post(manager, "/api/users", {"username":"new","display_name":"新人","password":"12345"}).status_code == 422
    created = credential_post(manager, "/api/users", {"username":"new","display_name":"新人","password":"123456"})
    assert created.status_code == 201 and created.json()["must_change_password"] is True
    new = client_with_password("new", "123456")
    assert new.get("/api/weeks/2026-10-12").status_code == 403
    assert new.get("/api/auth/me").json()["user"]["must_change_password"] is True
    reused = credential_post(new, "/api/auth/password", {"old_password":"123456","new_password":"123456"})
    assert reused.status_code == 400 and reused.json()["detail"] == "新密码不能与当前密码相同"
    assert credential_post(new, "/api/auth/password", {"old_password":"123456","new_password":"654321"}).status_code == 200
    assert new.get("/api/auth/me").status_code == 401
    assert client_with_password("new", "654321").get("/api/weeks/2026-10-12").status_code == 200
    assert credential_post(manager, f"/api/users/{created.json()['id']}/password", {"password":"abcdef"}).status_code == 200
    assert client_with_password("new", "abcdef").get("/api/weeks/2026-10-12").status_code == 403

def client_with_password(username, password):
    c = TestClient(app)
    response = credential_post(c, "/api/auth/login", {"username": username, "password": password})
    assert response.status_code == 200, response.text
    c.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return c

def test_report_admin_hidden_and_calendar_marks_task_group(monkeypatch):
    monkeypatch.setattr("app.main.current_work_week", lambda: date.fromisoformat("2026-10-12"))
    manager, alice = client("admin"), client("alice")
    week = "/api/weeks/2026-10-12"
    admin_task = mutate(manager, "POST", f"{week}/tasks", 0).json()
    alice_task = mutate(alice, "POST", f"{week}/tasks", 0).json()
    alice_id = next(u["id"] for u in manager.get("/api/users").json() if u["username"] == "alice")
    admin_id = next(u["id"] for u in manager.get("/api/users").json() if u["username"] == "admin")
    assert all(u["id"] != admin_id for u in alice.get("/api/reports/2026-10-12").json())
    assert alice.get(f"/api/reports/2026-10-12/users/{admin_id}").status_code == 404
    assert alice.get("/api/calendar/marks?year=2026&month=10&scope=reports").json() == ["2026-10-12"]
    assert manager.get("/api/calendar/marks?year=2026&month=10&scope=work").json() == ["2026-10-12"]
    assert alice.get("/api/calendar/marks?year=2026&month=11&scope=work").json() == []
    assert mutate(manager, "POST", "/api/weeks/2026-10-19/plans", 0).status_code == 201
    assert alice.get("/api/calendar/marks?year=2026&month=10&scope=reports").json() == ["2026-10-12"]
    assert manager.get("/api/calendar/marks?year=2026&month=10&scope=work").json() == ["2026-10-12", "2026-10-19"]
    task_id = alice_task["tasks"][0]["id"]
    changed = mutate(alice, "PATCH", f"{week}/tasks/{task_id}", 1, {"category_name":"开发相关", "task_group":"平台升级"}).json()
    assert changed["tasks"][0]["task_group"] == "平台升级"
    duplicated = mutate(alice, "POST", f"{week}/tasks/{task_id}/duplicate", 2).json()
    assert duplicated["tasks"][1]["task_group"] == "平台升级"
    monkeypatch.setattr("app.main.current_work_week", lambda: date(2026, 10, 19))
    carried = mutate(alice, "POST", "/api/weeks/2026-10-19/carry-over", 0, {"mode":"append"}).json()
    assert carried["tasks"][0]["task_group"] == "平台升级"
    assert alice.get(f"/api/reports/2026-10-12/users/{alice_id}").json()["tasks"][0]["category_name"] == "开发相关"

def test_meeting_crud_shared_access_and_filter():
    alice, bob = client("alice"), client("bob")
    payload = {"meeting_date":"2026-10-13", "meeting_type":"例会", "content":"项目同步", "needs_follow_up":True,
               "tasks":[{"name":"联调", "status":"50%"}, {"name":"验收", "status":None}]}
    created = alice.post("/api/meetings", json=payload)
    assert created.status_code == 201, created.text
    assert alice.post("/api/meetings", json={**payload, "needs_follow_up":False}).status_code == 422
    meeting_id = created.json()["id"]
    assert [t["position"] for t in created.json()["tasks"]] == [1, 2]
    assert bob.get(f"/api/meetings/{meeting_id}").status_code == 200
    assert bob.get("/api/meetings?status=50%25").json()["total"] == 1
    assert bob.get("/api/meetings?status=已完成").json()["total"] == 0
    assert bob.get("/api/meetings?status=未选择").json()["total"] == 1
    assert bob.get("/api/meetings?content=同步&date_from=2026-10-13&date_to=2026-10-13").json()["total"] == 1
    assert bob.get("/api/meetings?date_from=2026-10-14").json()["total"] == 0
    newer = {**payload, "meeting_date":"2026-10-14", "tasks":[]}
    assert bob.post("/api/meetings", json=newer).status_code == 201
    listed = alice.get("/api/meetings?page=1&page_size=1").json()
    assert listed["total"] == 2 and listed["items"][0]["meeting_date"] == "2026-10-14"
    assert bob.put(f"/api/meetings/{meeting_id}", json={**payload, "needs_follow_up":False, "tasks":[]}).json()["tasks"] == []
    assert alice.delete(f"/api/meetings/{meeting_id}").status_code == 200
    assert bob.get(f"/api/meetings/{meeting_id}").status_code == 404


def test_meeting_creator_and_unique_updaters():
    alice, bob = client("alice"), client("bob")
    payload = {"meeting_date": "2026-10-14", "meeting_type": "例会", "content": "人员记录"}
    created = alice.post("/api/meetings", json=payload).json()
    assert created["creator"]["username"] == "alice"
    assert created["updaters"] == []
    path = f"/api/meetings/{created['id']}"
    assert bob.put(path, json={**payload, "creator_id": 3}).status_code == 422
    for editor in (bob, alice, bob):
        updated = editor.put(path, json=payload)
        assert updated.status_code == 200, updated.text
    for result in (alice.get(path).json(), bob.get("/api/meetings").json()["items"][0]):
        assert result["creator"]["username"] == "alice"
        assert [u["username"] for u in result["updaters"]] == ["alice", "bob"]
    # Records predating attribution must remain readable and editable.
    from app.models import Meeting
    with SessionLocal() as db:
        legacy = Meeting(meeting_date=date(2026, 10, 13), meeting_type="历史", content="旧记录")
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    legacy_path = f"/api/meetings/{legacy_id}"
    assert alice.get(legacy_path).json()["creator"] is None
    result = bob.put(legacy_path, json=payload).json()
    assert result["creator"] is None
    assert [u["username"] for u in result["updaters"]] == ["bob"]
    assert alice.delete(path).status_code == 200
