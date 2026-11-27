"""看板聚合数据与演示数据重置。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require_roles
from ..seed import init_db
from ..serializers import board as build_board

router = APIRouter(tags=["board"])


@router.get("/api/board")
def get_board(db: Session = Depends(get_db)):
    return build_board(db)


@router.post("/api/admin/reset-demo")
def reset_demo(_: User = Depends(require_roles("dispatcher")), db: Session = Depends(get_db)):
    # init_db 使用独立会话与引擎；这里先结束当前请求会话事务
    db.close()
    init_db(reset=True, with_demo=True)
    return {"ok": True}
