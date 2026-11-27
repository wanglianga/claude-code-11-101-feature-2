"""班组：签到开工、人员清点、设备撤离、撤场登记。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Permit, User, Worker
from ..security import require_roles
from ..services import workflow

router = APIRouter(prefix="/api/crew", tags=["crew"])


class CheckInIn(BaseModel):
    worker_ids: list[int] | None = None


class EquipmentIn(BaseModel):
    removed: bool = True


def _permit(db: Session, permit_id: int) -> Permit:
    p = db.get(Permit, permit_id)
    if not p:
        raise HTTPException(status_code=404, detail="申请不存在")
    return p


@router.post("/permits/{permit_id}/check-in")
def check_in(
    permit_id: int,
    body: CheckInIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("crew", "dispatcher")),
):
    p = _permit(db, permit_id)
    if user.role == "crew" and user.team_id and p.team_id != user.team_id:
        raise HTTPException(status_code=403, detail="只能为本班组的作业申请签到")
    workflow.check_in(db, p, user, body.worker_ids)
    return {"ok": True, "status": p.status}


@router.post("/presences/{presence_id}/check-out")
def check_out_worker(
    presence_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("crew", "dispatcher")),
):
    from ..models import WorkerPresence
    from datetime import datetime

    pr = db.get(WorkerPresence, presence_id)
    if not pr:
        raise HTTPException(status_code=404, detail="进场记录不存在")
    pr.state = "checked_out"
    pr.check_out_at = datetime.now()
    db.commit()
    return {"ok": True}


@router.post("/sessions/{session_id}/check-out-all")
def check_out_all(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("crew", "dispatcher")),
):
    from ..models import WorkSession
    from datetime import datetime

    s = db.get(WorkSession, session_id)
    if not s:
        raise HTTPException(status_code=404, detail="作业会话不存在")
    now = datetime.now()
    for pr in s.presences:
        if pr.state == "on_site":
            pr.state = "checked_out"
            pr.check_out_at = now
    db.commit()
    return {"ok": True}


@router.post("/equipment/{equipment_id}/remove")
def remove_equipment(
    equipment_id: int,
    body: EquipmentIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("crew", "dispatcher")),
):
    from ..models import EquipmentItem
    from datetime import datetime

    e = db.get(EquipmentItem, equipment_id)
    if not e:
        raise HTTPException(status_code=404, detail="设备记录不存在")
    e.state = "removed" if body.removed else "on_site"
    e.removed_at = datetime.now() if body.removed else None
    db.commit()
    return {"ok": True}


@router.post("/permits/{permit_id}/withdraw")
def withdraw(
    permit_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("crew", "dispatcher")),
):
    p = _permit(db, permit_id)
    workflow.withdraw(db, p, user)
    return {"ok": True, "status": p.status}
