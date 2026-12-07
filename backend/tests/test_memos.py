from datetime import datetime, timedelta, timezone

from .test_api import clean_db, client
from app.memos import dispatch_due_memos


def test_private_memos_and_reminders():
    owner, admin = client("alice"), client("admin")
    position = dict(x=50, y=60, rotation=-8, scale=1.2)
    content = dict(content="只给自己看的提醒", color="honey",
                   remind_at=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    created = owner.post("/api/memos", json={**position, **content})
    assert created.status_code == 201, created.text
    note = created.json()
    path = f"/api/memos/{note['id']}"
    assert owner.get("/api/memos").json()[0]["color"] == "honey"
    assert owner.put(path, json={**content, "color": "#2a507c"}).json()["color"] == "#2a507c"
    for invalid in ("red", "#abc", "#12z456", "rgb(0,0,0)", "#12345678"):
        assert owner.put(path, json={**content, "color": invalid}).status_code == 422
    assert owner.get("/api/memos").json()[0]["color"] == "#2a507c"
    assert admin.get("/api/memos").json() == []
    assert admin.put(path, json=content).status_code == 404
    assert admin.patch("/api/memos/layout", json={"positions": [{
        **position, "id": note["id"], "x": 0,
    }]}).status_code == 404
    assert admin.post(f"{path}/confirm").status_code == 404
    assert admin.delete(path).status_code == 404

    assert dispatch_due_memos() == 1
    assert dispatch_due_memos() == 0
    messages = "/api/notifications?kind=备忘提醒"
    assert admin.get(f"{messages}&all_users=true").json()["total"] == 0
    message, = owner.get(messages).json()["items"]
    assert message["title"] == content["content"]
    assert message["target"] == {"memo": note["id"]}
    assert not message["is_read"]

    assert owner.patch("/api/memos/layout", json={"positions": [{
        **position, "id": note["id"], "x": 120,
    }]}).status_code == 200
    assert owner.get("/api/memos").json()[0]["x"] == 120
    confirmed = owner.post(f"{path}/confirm").json()
    assert confirmed["confirmed_at"]
    assert owner.get(messages).json()["items"][0]["is_read"]
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert owner.put(path, json={**content, "remind_at": future}).json()["confirmed_at"] is None
    assert owner.post(f"{path}/confirm").status_code == 409
    assert dispatch_due_memos() == 0
    assert owner.delete(path).status_code == 200
    assert owner.get("/api/memos").json() == []
