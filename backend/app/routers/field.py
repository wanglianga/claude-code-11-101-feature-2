"""现场员：逐项确认警示/隔离/入口告知，下发模拟布控指令。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ControlItem, User
from ..security import require_roles
from ..services import workflow

router = APIRouter(prefix="/api/items", tags=["field"])


class ManualConfirmIn(BaseModel):
    note: str = ""


def _get_item(db: Session, item_id: int) -> ControlItem:
    item = db.get(ControlItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="控制条目不存在")
    return item


@router.post("/{item_id}/dispatch")
def dispatch(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("field", "dispatcher")),
):
    item = _get_item(db, item_id)
    cmd = workflow.dispatch_item(db, item, user)
    return {"ok": True, "command_no": cmd.command_no, "command_id": cmd.id}


@router.post("/{item_id}/confirm")
def manual_confirm(
    item_id: int,
    body: ManualConfirmIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("field")),
):
    item = _get_item(db, item_id)
    receipt, disposition = workflow.manual_confirm_item(db, item, user, body.note)
    return {"ok": True, "disposition": disposition, "receipt_no": receipt.receipt_no}
