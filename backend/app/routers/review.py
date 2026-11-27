"""复核员：依据现场回执做联合通车确认。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Permit, User
from ..security import require_roles
from ..services import workflow

router = APIRouter(prefix="/api/review", tags=["review"])


class OpeningIn(BaseModel):
    note: str = ""


@router.get("/permits/{permit_id}/precheck")
def precheck(
    permit_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("reviewer", "dispatcher", "field", "crew")),
):
    p = db.get(Permit, permit_id)
    if not p:
        raise HTTPException(status_code=404, detail="申请不存在")
    return workflow.opening_precheck(db, p)


@router.post("/permits/{permit_id}/opening")
def opening(
    permit_id: int,
    body: OpeningIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("reviewer")),
):
    p = db.get(Permit, permit_id)
    if not p:
        raise HTTPException(status_code=404, detail="申请不存在")
    op = workflow.issue_opening(db, p, user, body.note)
    return {"ok": True, "opening_code": op.code}
