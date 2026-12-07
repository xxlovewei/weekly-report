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


def test_undo_redo_snapshots_each_action_and_keeps_reminders():
    owner, admin = client("alice"), client("admin")
    url = "/api/memos"
    def change(direction):
        response = owner.post(f"{url}/history/{direction}")
        assert response.status_code == 200, response.text
        return response.json()

    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    original = dict(content="旧文字", color="mint", x=50, y=40, scale=1.2, rotation=9, remind_at=due)
    first = owner.post(url, json=original).json()
    assert change("undo") == []
    assert change("redo") == [first]
    second = owner.post(url, json={**original, "content": "第二张", "remind_at": None}).json()
    ids = [first["id"], second["id"]]
    path = f"{url}/{ids[0]}"
    assert owner.put(path, json=dict(content="新文字", color="#444444", remind_at=due)).status_code == 200
    assert change("undo")[0]["content"] == "旧文字"
    assert change("redo")[0]["content"] == "新文字"

    def layout(points):
        response = owner.patch(f"{url}/layout", json={"positions": points})
        assert response.status_code == 200, response.text

    layout([dict(id=ids[0], x=95, y=45, scale=1.5, rotation=-40)])
    assert change("undo")[0]["rotation"] == 9
    moved = change("redo")[0]
    assert (moved["x"], moved["scale"], moved["rotation"]) == (95, 1.5, -40)
    layout([dict(id=note_id, x=i * 250, y=0, scale=1, rotation=0) for i, note_id in enumerate(ids)])
    assert [note["x"] for note in change("undo")] == [95, 50]
    assert [note["x"] for note in change("redo")] == [0, 250]

    assert dispatch_due_memos() == 1
    confirmed = owner.post(f"{path}/confirm").json()
    message, = owner.get("/api/notifications?kind=备忘提醒").json()["items"]
    assert owner.delete(path).status_code == 200
    assert owner.get("/api/notifications?kind=备忘提醒").json()["total"] == 0
    assert admin.post(f"{url}/history/undo").json() == []
    assert change("undo")[0] == confirmed
    assert dispatch_due_memos() == 0
    assert owner.get("/api/notifications?kind=备忘提醒").json()["items"] == [message]
    assert change("redo") == [{**second, "x": 250, "y": 0, "scale": 1, "rotation": 0}]
    assert change("undo")[0] == confirmed
    layout([dict(id=ids[0], x=11, y=0, scale=1, rotation=0)])
    assert change("redo")[0]["x"] == 11
    assert change("undo")[0]["confirmed_at"] == confirmed["confirmed_at"]
