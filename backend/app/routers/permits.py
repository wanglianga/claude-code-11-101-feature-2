"""占道申请与调度员审批/撤销/重核。"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Permit, User
from ..security import get_current_user, require_roles
from ..services import workflow

router = APIRouter(prefix="/api/permits", tags=["permits"])


class PermitIn(BaseModel):
    code: str | None = None
    title: str
    lane_no: int = Field(ge=1, le=3)
    work_start_m: int = Field(ge=0)
    work_end_m: int = Field(ge=10)
    work_start_at: datetime
    work_end_at: datetime
    strategy: str = "precise"
    padding_m: int = 150
    team_id: int
    contact_name: str = ""
    contact_phone: str = ""
    submit_note: str = ""
    status: str = "submitted"


class ApproveIn(BaseModel):
    strategy: str | None = None


class ReasonIn(BaseModel):
    reason: str = ""


class ReissueIn(BaseModel):
    note: str = ""


def _get_permit(db: Session, permit_id: int) -> Permit:
    p = db.get(Permit, permit_id)
    if not p:
        raise HTTPException(status_code=404, detail="申请不存在")
    return p


@router.get("")
def list_permits(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return [
        {"id": p.id, "code": p.code, "title": p.title, "status": p.status}
        for p in db.scalars(select(Permit).order_by(Permit.id)).all()
    ]


@router.post("")
def create_permit(
    body: PermitIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    if body.work_end_m <= body.work_start_m:
        raise HTTPException(status_code=422, detail="作业终点必须大于起点")
    if body.strategy not in ("precise", "unit100"):
        raise HTTPException(status_code=422, detail="控制组织方式只能是 precise / unit100")

    code = body.code or f"YG-{datetime.now().year}-{int(datetime.now().timestamp()) % 100000:05d}"
    if db.scalar(select(Permit).where(Permit.code == code)):
        raise HTTPException(status_code=409, detail=f"申请编号 {code} 已存在")

    p = Permit(
        code=code,
        title=body.title,
        road_id=1,
        lane_no=body.lane_no,
        work_start_m=body.work_start_m,
        work_end_m=body.work_end_m,
        work_start_at=body.work_start_at,
        work_end_at=body.work_end_at,
        strategy=body.strategy,
        padding_m=body.padding_m,
        team_id=body.team_id,
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        submit_note=body.submit_note,
        status="submitted" if body.status != "draft" else "draft",
        created_by=user.id,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return {"id": p.id, "code": p.code}


@router.post("/{permit_id}/approve")
def approve(
    permit_id: int,
    body: ApproveIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    p = _get_permit(db, permit_id)
    strategy = body.strategy if body else None
    workflow.approve_permit(db, p, user, strategy)
    return {"ok": True, "current_revision": p.current_revision, "status": p.status}


@router.post("/{permit_id}/reject")
def reject(
    permit_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    p = _get_permit(db, permit_id)
    workflow.reject_permit(db, p, user, body.reason)
    return {"ok": True, "status": p.status}


@router.post("/{permit_id}/revoke")
def revoke(
    permit_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    p = _get_permit(db, permit_id)
    workflow.revoke_permit(db, p, user, body.reason)
    return {"ok": True, "status": p.status}


@router.post("/{permit_id}/reissue")
def reissue(
    permit_id: int,
    body: ReissueIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    p = _get_permit(db, permit_id)
    workflow.reissue_permit(db, p, user, body.note)
    return {"ok": True, "current_revision": p.current_revision, "status": p.status}


@router.get("/{permit_id}/opening-precheck")
def opening_precheck(
    permit_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    p = _get_permit(db, permit_id)
    return workflow.opening_precheck(db, p)
