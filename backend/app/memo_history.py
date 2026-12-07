from datetime import datetime

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, select

from .models import MemoAction, MemoNote, Notification, User

MEMO_KIND = "备忘提醒"
POSITION_FIELDS = ("x", "y", "scale", "rotation")
CONTENT_FIELDS = ("content", "color")
NOTE_FIELDS = (*CONTENT_FIELDS, *POSITION_FIELDS, "reminder")
HISTORY_LIMIT = 50


def lock_wall(db, user_id):
    # 同一个账号的操作串行入栈，其他账号仍可并行编辑。
    # 使用不锁定外键的行锁，提醒发送仍可插入引用同一用户的消息。
    db.scalar(select(User.id).where(User.id == user_id).with_for_update(key_share=True))


def memo_message(row):
    return (Notification.user_id == row.user_id, Notification.event_key == f"memo:{row.id}")


def clear_message(db, row):
    db.execute(delete(Notification).where(*memo_message(row)))


def snapshot(db, row, fields=NOTE_FIELDS):
    state = {key: getattr(row, key) for key in fields if key != "reminder"}
    if "reminder" in fields:
        message = db.scalar(select(Notification).where(*memo_message(row)))
        state["reminder"] = {
            "remind_at": row.remind_at, "sent_at": row.sent_at, "confirmed_at": row.confirmed_at,
            "message": {key: getattr(message, key) for key in ("id", "title", "is_read", "created_at")}
            if message else None,
        }
    return jsonable_encoder(state)


def record_action(db, user_id, changes):
    if not changes:
        return
    db.execute(delete(MemoAction).where(MemoAction.user_id == user_id, MemoAction.undone.is_(True)))
    db.add(MemoAction(user_id=user_id, changes=changes))
    db.flush()
    excess = (select(MemoAction.id).where(MemoAction.user_id == user_id)
              .order_by(MemoAction.id.desc()).offset(HISTORY_LIMIT))
    db.execute(delete(MemoAction).where(MemoAction.id.in_(excess)))


def restore_reminder(db, row, reminder):
    clear_message(db, row)
    for key in ("remind_at", "sent_at", "confirmed_at"):
        value = reminder[key]
        setattr(row, key, datetime.fromisoformat(value) if value else None)
    if message := reminder["message"]:
        # 保留原消息编号和已读状态，恢复便签时不会重新弹出已发送的提醒。
        db.add(Notification(
            id=message["id"], user_id=row.user_id, kind=MEMO_KIND, event_key=f"memo:{row.id}",
            title=message["title"], is_read=message["is_read"],
            created_at=datetime.fromisoformat(message["created_at"]),
        ))


def replay_action(db, user_id, redo):
    lock_wall(db, user_id)
    action = db.scalar(select(MemoAction).where(MemoAction.user_id == user_id, MemoAction.undone.is_(redo))
                       .order_by(MemoAction.id.asc() if redo else MemoAction.id.desc()).limit(1))
    if action is None:
        return
    changes = action.changes
    ids = [change["id"] for change in changes]
    rows = {row.id: row for row in db.scalars(select(MemoNote).where(
        MemoNote.user_id == user_id, MemoNote.id.in_(ids),
    ).order_by(MemoNote.id).with_for_update())}
    inverse = []
    for change in changes:
        note_id, state = change["id"], change["state"]
        row = rows.get(note_id)
        if state is None:
            if row is None:
                raise HTTPException(409, "便签已发生变化，无法恢复操作")
            inverse.append({"id": note_id, "state": snapshot(db, row)})
            clear_message(db, row)
            db.delete(row)
            continue
        if row is None:
            if set(state) != set(NOTE_FIELDS):
                raise HTTPException(409, "便签已发生变化，无法恢复操作")
            inverse.append({"id": note_id, "state": None})
            row = MemoNote(id=note_id, user_id=user_id)
            db.add(row)
        else:
            inverse.append({"id": note_id, "state": snapshot(db, row, state)})
        for key, value in state.items():
            if key != "reminder":
                setattr(row, key, value)
        if "reminder" in state:
            restore_reminder(db, row, state["reminder"])
    action.changes = inverse
    action.undone = not redo
