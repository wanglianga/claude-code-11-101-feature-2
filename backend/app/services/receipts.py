"""回执入库与处置：重复回执幂等、过期修订回执隔离，绝不重开旧许可。"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Command, ControlItem, Device, Permit, Receipt


def apply_receipt(
    db: Session,
    *,
    permit_id: int,
    revision_no: int,
    action: str,
    result: str,
    receipt_no: str | None = None,
    command_id: int | None = None,
    device_id: int | None = None,
    item_id: int | None = None,
    source: str = "simulator",
    note: str = "",
) -> tuple[Receipt, str, bool]:
    """返回 (回执记录, 处置结果, 是否本次新处理)。

    disposition: applied / duplicate / stale
    - duplicate: receipt_no 已出现过，完全不改状态；
    - stale: 修订号不是当前有效修订（过期指令/旧解除回执晚到），只留痕不应用。
    """
    receipt_no = receipt_no or f"RCPT-{uuid.uuid4().hex[:16].upper()}"

    existed = db.scalar(select(Receipt).where(Receipt.receipt_no == receipt_no))
    if existed is not None:
        return existed, "duplicate", False

    permit = db.get(Permit, permit_id)
    disposition = "applied"
    stale_reason = ""
    if permit is None:
        disposition = "stale"
        stale_reason = "许可不存在"
    else:
        rev = next(
            (r for r in permit.revisions if r.revision_no == revision_no),
            None,
        )
        if rev is None:
            disposition = "stale"
            stale_reason = f"许可不存在第 {revision_no} 次控制修订"
        elif revision_no != permit.current_revision or rev.status != "current":
            disposition = "stale"
            stale_reason = (
                f"回执引用第 {revision_no} 次修订（{rev.status}），"
                f"当前有效为第 {permit.current_revision} 次修订；不得据此重开旧许可"
            )

    receipt = Receipt(
        receipt_no=receipt_no,
        command_id=command_id,
        permit_id=permit_id,
        revision_no=revision_no,
        device_id=device_id,
        item_id=item_id,
        action=action,
        result=result,
        source=source,
        disposition=disposition,
        note=(note + (" | " + stale_reason if stale_reason else "")).strip(" |"),
    )
    db.add(receipt)

    if disposition == "applied":
        _apply_state(db, action=action, result=result, item_id=item_id, device_id=device_id)

    if command_id is not None:
        cmd = db.get(Command, command_id)
        if cmd is not None and cmd.status == "pending":
            cmd.status = "responded"

    db.commit()
    db.refresh(receipt)
    return receipt, disposition, True


def _apply_state(
    db: Session,
    *,
    action: str,
    result: str,
    item_id: int | None,
    device_id: int | None,
) -> None:
    now = datetime.now()
    item = db.get(ControlItem, item_id) if item_id else None
    device = db.get(Device, device_id) if device_id else None

    if action == "deploy":
        if result == "confirmed":
            if item is not None:
                item.status = "confirmed"
                item.confirmed_at = now
            if device is not None:
                device.status = "confirmed"
        else:  # rejected：布控被模拟设备/现场退回，需要重新下发
            if item is not None:
                item.status = "failed"
            if device is not None:
                device.status = "rejected"
    elif action == "remove":
        if result == "confirmed":
            if device is not None:
                device.status = "removed"
            if item is not None:
                item.status = "removed"
        else:
            # 解除被拒：防护仍须保留
            if device is not None and device.status == "removing":
                device.status = "confirmed"


def schedule_auto_response(command_id: int, delay_seconds: float, outcome: str) -> None:
    """守护线程延迟后用独立 DB 会话自动回执；指令已被人工回执则跳过。"""

    def _fire() -> None:
        import time

        time.sleep(max(0.0, delay_seconds))
        db = SessionLocal()
        try:
            cmd = db.get(Command, command_id)
            if cmd is None or cmd.status != "pending":
                return
            result = "confirmed" if outcome == "auto_success" else "rejected"
            apply_receipt(
                db,
                permit_id=cmd.permit_id,
                revision_no=cmd.revision_no,
                action=cmd.action,
                result=result,
                receipt_no=f"RCPT-{cmd.command_no}-AUTO",
                command_id=cmd.id,
                device_id=cmd.device_id,
                item_id=cmd.item_id,
                source="simulator-auto",
                note=f"模拟器延迟 {delay_seconds}s 自动回执",
            )
        finally:
            db.close()

    timer = threading.Timer(max(0.0, delay_seconds), _fire)
    timer.daemon = True
    timer.start()
