"""布控模拟器：配置延迟/拒绝、人工模拟回执、重传、注入过期修订回执。

全部设备与链路均为虚构，不连接任何真实交通设施。
"""
from __future__ import annotations

import threading
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..models import Command, Device, Receipt, User
from ..security import require_roles
from ..services.receipts import apply_receipt

router = APIRouter(prefix="/api/simulator", tags=["simulator"])


class DeviceConfigIn(BaseModel):
    sim_mode: str | None = None  # manual / auto_success / auto_reject
    sim_delay_seconds: float | None = None


class RespondIn(BaseModel):
    result: str = "confirmed"  # confirmed / rejected
    delay_seconds: float = 0.0
    note: str = "模拟器人工触发回执"


class InjectIn(BaseModel):
    permit_id: int
    revision_no: int = 1
    action: str = "remove"  # deploy / remove
    result: str = "confirmed"
    delay_seconds: float = 0.0
    note: str = "人工注入：迟到的旧修订回执"


@router.put("/devices/{device_id}/config")
def device_config(
    device_id: int,
    body: DeviceConfigIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("field", "dispatcher")),
):
    d = db.get(Device, device_id)
    if not d:
        raise HTTPException(404, "设备不存在")
    if body.sim_mode is not None:
        if body.sim_mode not in ("manual", "auto_success", "auto_reject"):
            raise HTTPException(422, "sim_mode 非法")
        d.sim_mode = body.sim_mode
    if body.sim_delay_seconds is not None:
        d.sim_delay_seconds = max(0.0, min(60.0, body.sim_delay_seconds))
    db.commit()
    return {"ok": True}


def _delayed_apply(delay: float, kwargs: dict) -> None:
    def _run():
        time.sleep(max(0.0, delay))
        db = SessionLocal()
        try:
            apply_receipt(db, **kwargs)
        finally:
            db.close()

    t = threading.Thread(target=_run, daemon=True)
    t.start()


@router.post("/commands/{command_id}/respond")
def respond_command(
    command_id: int,
    body: RespondIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("field", "dispatcher")),
):
    cmd = db.get(Command, command_id)
    if not cmd:
        raise HTTPException(404, "指令不存在")
    if body.result not in ("confirmed", "rejected"):
        raise HTTPException(422, "result 非法")

    kwargs = dict(
        permit_id=cmd.permit_id,
        revision_no=cmd.revision_no,
        action=cmd.action,
        result=body.result,
        receipt_no=f"RCPT-{cmd.command_no}-{uuid.uuid4().hex[:6].upper()}",
        command_id=cmd.id,
        device_id=cmd.device_id,
        item_id=cmd.item_id,
        source="simulator-manual",
        note=body.note,
    )
    if body.delay_seconds > 0:
        _delayed_apply(body.delay_seconds, kwargs)
        return {"ok": True, "scheduled": True, "delay_seconds": body.delay_seconds}

    receipt, disposition, applied = apply_receipt(db, **kwargs)
    return {"ok": True, "disposition": disposition, "receipt_no": receipt.receipt_no}


@router.post("/receipts/{receipt_id}/retransmit")
def retransmit_receipt(
    receipt_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("field", "dispatcher")),
):
    old = db.get(Receipt, receipt_id)
    if not old:
        raise HTTPException(404, "回执不存在")
    # 沿用原 receipt_no —— 必须被识别为重复回执，状态不变
    receipt, disposition, applied = apply_receipt(
        db,
        permit_id=old.permit_id,
        revision_no=old.revision_no,
        action=old.action,
        result=old.result,
        receipt_no=old.receipt_no,
        command_id=old.command_id,
        device_id=old.device_id,
        item_id=old.item_id,
        source=old.source + "-retransmit",
        note="模拟器重传同一回执",
    )
    return {
        "ok": True,
        "disposition": disposition,
        "applied": applied,
        "receipt_no": old.receipt_no,
        "message": "重复回执已幂等忽略，未改变任何状态" if disposition == "duplicate" else "已处理",
    }


@router.post("/commands/{command_id}/retransmit-last")
def retransmit_command_last(
    command_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("field", "dispatcher")),
):
    rcpt = db.scalar(
        select(Receipt)
        .where(Receipt.command_id == command_id)
        .order_by(Receipt.id.desc())
        .limit(1)
    )
    if not rcpt:
        raise HTTPException(409, "该指令还没有回执可重传")
    return retransmit_receipt(rcpt.id, db, user)


@router.post("/inject")
def inject_receipt(
    body: InjectIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("field", "dispatcher", "reviewer")),
):
    """故意注入任意修订号的回执，用于验证“旧解除回执晚到”被标记 stale。"""
    if body.delay_seconds > 0:
        kwargs = dict(
            permit_id=body.permit_id,
            revision_no=body.revision_no,
            action=body.action,
            result=body.result,
            receipt_no=f"INJECT-{uuid.uuid4().hex[:12].upper()}",
            source="inject-late",
            note=body.note,
        )
        _delayed_apply(body.delay_seconds, kwargs)
        return {"ok": True, "scheduled": True, "delay_seconds": body.delay_seconds}

    receipt, disposition, applied = apply_receipt(
        db,
        permit_id=body.permit_id,
        revision_no=body.revision_no,
        action=body.action,
        result=body.result,
        receipt_no=f"INJECT-{uuid.uuid4().hex[:12].upper()}",
        source="inject-late",
        note=body.note,
    )
    return {
        "ok": True,
        "disposition": disposition,
        "applied": applied,
        "receipt_no": receipt.receipt_no,
        "message": {
            "stale": "旧修订回执已留痕并隔离，未重开旧许可、未改变控制状态",
            "duplicate": "重复回执被幂等忽略",
            "applied": "回执有效并已应用",
        }.get(disposition, ""),
    }
