from datetime import datetime, timezone
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal, get_db
from .main import Input, active_session
from .models import MemoNote, Notification, User
from .memo_history import (MEMO_KIND, clear_message, lock_wall, memo_message, record_action,
                           replay_action, snapshot)

logger = logging.getLogger(__name__)


def dispatch_due_memos():
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        rows = db.scalars(
            select(MemoNote).join(User).where(
                MemoNote.remind_at <= now, MemoNote.sent_at.is_(None),
                MemoNote.confirmed_at.is_(None), User.is_active.is_(True), User.is_deleted.is_(False),
            ).order_by(MemoNote.remind_at, MemoNote.id).limit(100)
            .with_for_update(of=MemoNote, skip_locked=True)
        ).all()
        # 锁定到期标签，消息和发送状态在同一事务中提交，避免多个进程重复发送。
        for row in rows:
            row.sent_at = now
            db.add(Notification(user_id=row.user_id, kind=MEMO_KIND, title=row.content[:100],
                                event_key=f"memo:{row.id}"))
    return len(rows)


async def run_reminders():
    while True:
        try:
            if await run_in_threadpool(dispatch_due_memos) == 100:
                continue
        except Exception:
            logger.exception("备忘提醒发送失败")
        await asyncio.sleep(5)


@asynccontextmanager
async def memo_lifespan(app):
    worker = asyncio.create_task(run_reminders())
    try:
        yield
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


router = APIRouter(prefix="/api/memos", lifespan=memo_lifespan)


class Position(Input):
    x: float = Field(ge=-100000, le=100000)
    y: float = Field(ge=-100000, le=100000)
    scale: float = Field(ge=0.25, le=4)
    rotation: float = Field(ge=-180, le=180)


class PositionedNote(Position):
    id: int


class Layout(Input):
    positions: list[PositionedNote] = Field(min_length=1, max_length=500)


class NoteContent(Input):
    content: str = Field(min_length=1, max_length=2000)
    # 兼容旧标签的颜色名称，自定义颜色只接受不透明的 RGB 十六进制值。
    color: str = Field(pattern=r"^(honey|mint|lavender|peach|sky|#[0-9a-fA-F]{6})$")
    remind_at: AwareDatetime | None = None


class NewNote(NoteContent, Position):
    pass


def serialize(row):
    return {key: getattr(row, key) for key in (
        "id", "content", "color", "x", "y", "scale", "rotation", "remind_at", "confirmed_at",
    )}


def owned_note(db, user_id, note_id):
    # 所有角色一律使用登录用户过滤，包括写入时的行锁查询。
    row = db.scalar(select(MemoNote).where(MemoNote.id == note_id, MemoNote.user_id == user_id)
                    .with_for_update())
    if row is None:
        raise HTTPException(404, "备忘标签不存在")
    return row


def wall_notes(db, user_id):
    return [serialize(row) for row in db.scalars(select(MemoNote).where(
        MemoNote.user_id == user_id,
    ).order_by(MemoNote.id))]


@router.get("")
def list_memos(auth=Depends(active_session), db: Session = Depends(get_db)):
    return wall_notes(db, auth[0].id)


@router.post("/history/{direction}")
def restore_history(direction: Literal["undo", "redo"], auth=Depends(active_session), db: Session = Depends(get_db)):
    user_id = auth[0].id
    replay_action(db, user_id, redo=direction == "redo")
    notes = wall_notes(db, user_id)
    db.commit()
    return notes


@router.post("", status_code=201)
def create_memo(data: NewNote, auth=Depends(active_session), db: Session = Depends(get_db)):
    user_id = auth[0].id
    lock_wall(db, user_id)
    if len(db.scalars(select(MemoNote.id).where(MemoNote.user_id == user_id).limit(500)).all()) >= 500:
        raise HTTPException(409, "标签数量已达上限（500 张）")
    row = MemoNote(user_id=user_id, **data.model_dump())
    db.add(row)
    db.flush()
    record_action(db, user_id, [{"id": row.id, "state": None}])
    item = serialize(row)
    db.commit()
    return item


@router.patch("/layout")
def arrange_memos(data: Layout, auth=Depends(active_session), db: Session = Depends(get_db)):
    user_id = auth[0].id
    lock_wall(db, user_id)
    positions = {item.id: item for item in data.positions}
    rows = db.scalars(select(MemoNote).where(
        MemoNote.user_id == user_id, MemoNote.id.in_(positions),
    ).order_by(MemoNote.id).with_for_update()).all()
    if len(rows) != len(positions):
        raise HTTPException(404, "备忘标签不存在")
    changes = []
    for row in rows:
        updates = {key: value for key, value in positions[row.id].model_dump(exclude={"id"}).items()
                   if getattr(row, key) != value}
        if updates:
            changes.append({"id": row.id, "state": snapshot(db, row, updates)})
            for key, value in updates.items():
                setattr(row, key, value)
    record_action(db, user_id, changes)
    db.commit()
    return {"ok": True}


@router.put("/{note_id}")
def edit_memo(note_id: int, data: NoteContent, auth=Depends(active_session), db: Session = Depends(get_db)):
    user_id = auth[0].id
    lock_wall(db, user_id)
    row = owned_note(db, user_id, note_id)
    changes = [key for key in ("content", "color") if getattr(row, key) != getattr(data, key)]
    if row.remind_at != data.remind_at:
        changes.append("reminder")
    if changes:
        record_action(db, user_id, [{"id": row.id, "state": snapshot(db, row, changes)}])
    if "reminder" in changes:
        clear_message(db, row)
        row.sent_at = row.confirmed_at = None
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    item = serialize(row)
    db.commit()
    return item


@router.post("/{note_id}/confirm")
def confirm_memo(note_id: int, auth=Depends(active_session), db: Session = Depends(get_db)):
    row = owned_note(db, auth[0].id, note_id)
    now = datetime.now(timezone.utc)
    if row.remind_at is None or row.remind_at > now:
        raise HTTPException(409, "提醒尚未到期")
    if row.confirmed_at is None:
        row.confirmed_at = now
        message = db.scalar(select(Notification).where(
            *memo_message(row),
        ))
        if message:
            message.is_read = True
    item = serialize(row)
    db.commit()
    return item


@router.delete("/{note_id}")
def delete_memo(note_id: int, auth=Depends(active_session), db: Session = Depends(get_db)):
    user_id = auth[0].id
    lock_wall(db, user_id)
    row = owned_note(db, user_id, note_id)
    record_action(db, user_id, [{"id": row.id, "state": snapshot(db, row)}])
    clear_message(db, row)
    db.delete(row)
    db.commit()
    return {"ok": True}
