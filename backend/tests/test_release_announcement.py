from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

# 先加载现有测试夹具，使应用只连接隔离测试库。
from tests.test_api import clean_db
from app.db import SessionLocal
from app.access import Access
from app.models import Notification, ReleaseRecord, User
from app.notifications import stream_snapshot
from app.release_announcement import announce_release


def session_with_access(account, db):
    # 消息推送和真实请求使用相同的即时授权信息。
    user = db.get(User, account if isinstance(account,int) else account.id)
    user.access = Access(db, user)
    return user, None


def test_release_announces_only_after_confirmation_and_legacy_delivery_is_idempotent(monkeypatch):
    message = "版本v2.3.1已更新🎉，请刷新页面🔄️体验吧"
    with SessionLocal() as db:
        db.add(ReleaseRecord(version="2.3.1", description="更新说明"))
        db.commit()
    monkeypatch.setattr("app.notifications.active_session", session_with_access)
    with SessionLocal() as db:
        users = db.scalars(select(User).order_by(User.id)).all()
    active, connected, offline = users
    opened_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    def snapshot(user, version, cursor=0, reconnect=False, connected_at=opened_at):
        return stream_snapshot(user, user.id, cursor, version, reconnect, connected_at)

    assert snapshot(active, "2.3.0")["release"] is None
    with pytest.raises(ValueError):
        announce_release("2.3.2")
    assert announce_release("2.3.1")
    assert not announce_release("2.3.1")
    assert snapshot(active, "2.3.0")["release"] == {
        "version": "2.3.1", "message": message,
    }
    assert snapshot(active, "2.3.1")["release"] is None
    assert snapshot(offline, None, cursor=None, connected_at=datetime.now(timezone.utc))["messages"] == []
    legacy = snapshot(active, None, reconnect=True)
    assert legacy["messages"][0]["title"] == message
    assert snapshot(active, None, cursor=legacy["cursor"], reconnect=True)["messages"] == []
    assert snapshot(connected, None, cursor=None)["messages"][0]["title"] == message
    with SessionLocal() as db:
        assert set(db.scalars(select(Notification.user_id))) == {active.id, connected.id}
        record = db.scalar(select(ReleaseRecord))
        record.announced_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    # 带版本号的旧页面恢复连接时，仍可收到已发布版本。
    assert snapshot(offline, "2.3.0")["release"] == {"version": "2.3.1", "message": message}
    assert snapshot(offline, "2.3.1")["release"] is None
    assert snapshot(offline, None, reconnect=True)["messages"] == []


def test_release_desktop_delivery_is_compatible_with_open_old_tabs(monkeypatch):
    with SessionLocal.begin() as db:
        db.add_all([ReleaseRecord(version=version, description="更新说明") for version in ("2.4.2", "2.4.3")])
        users = db.scalars(select(User).order_by(User.id)).all()
        old_client, new_client, offline = [user.id for user in users]
    monkeypatch.setattr("app.notifications.active_session", session_with_access)
    opened_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    def snapshot(user_id, version, cursor=0):
        return stream_snapshot(user_id, user_id, cursor, version, False, opened_at)

    assert announce_release("2.4.2")
    old = snapshot(old_client, "2.4.1")
    assert old["release"]["version"] == "2.4.2"
    message, = old["messages"]
    assert message["kind"] == "系统通知" and "2.4.2" in message["title"]
    assert snapshot(old_client, "2.4.1", old["cursor"])["messages"] == []
    assert snapshot(old_client, "2.4.2")["messages"] == []
    assert snapshot(new_client, "2.4.2")["release"] is None
    assert announce_release("2.4.3")
    new = snapshot(new_client, "2.4.2")
    assert new["release"]["version"] == "2.4.3" and not new["messages"]
    with SessionLocal.begin() as db:
        record = db.scalar(select(ReleaseRecord).where(ReleaseRecord.version == "2.4.3"))
        record.announced_at = datetime.now(timezone.utc) - timedelta(hours=1)
        previous = db.scalar(select(ReleaseRecord).where(ReleaseRecord.version == "2.4.2"))
        previous.announced_at = record.announced_at - timedelta(days=1)
    late = snapshot(offline, "2.4.1")
    assert late["release"]["version"] == "2.4.3" and not late["messages"]
