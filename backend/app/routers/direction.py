"""方向切换办理 API + 本地虚构模拟器控制面。

全部道路/设备/车辆均为虚构模拟，不连接任何真实交通设施。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..ds_serializer import serialize_state
from ..models import User
from ..security import require_roles
from ..services import direction as svc

router = APIRouter(prefix="/api/direction-switch", tags=["direction-switch"])

OPERATORS = ("field", "dispatcher")
REVIEWERS = ("field", "dispatcher", "reviewer")


# ------------------------------------------------------------------ 入参模型


class VersionIn(BaseModel):
    expected_version: int | None = None


class StrategyIn(BaseModel):
    strategy: str
    expected_version: int | None = None


class DirectionIn(BaseModel):
    target_direction: str
    expected_version: int | None = None


class NoteVersionIn(BaseModel):
    note: str = ""
    expected_version: int | None = None


class DeviceActIn(BaseModel):
    action: str  # close / open
    expected_version: int | None = None


class ManualBoundaryIn(BaseModel):
    state: str  # open / closed
    note: str = "人工现场复核"
    expected_version: int | None = None


class SimConfigIn(BaseModel):
    sim_mode: str


class ReconcileIn(BaseModel):
    actual_count: int = Field(ge=0)
    note: str = "现场人工清点复核"
    expected_version: int | None = None


class CancelIn(BaseModel):
    reason: str = "操作员取消"
    expected_version: int | None = None


class RespondIn(BaseModel):
    result: str = "confirmed"
    note: str = "模拟器人工触发回执"
    receipt_no: str | None = None


class ResetIn(BaseModel):
    gate_state: str = "closed"  # closed / open，便于布置“关门失败”场景


class AdvanceIn(BaseModel):
    minutes: int = 1


class VehicleEventIn(BaseModel):
    segment: str
    kind: str  # entry / exit
    seq: int | None = None
    phase: int | None = None
    at_min: int | None = None
    vehicle_ref: str | None = None
    source: str | None = None
    note: str | None = None


class DrainIn(BaseModel):
    segment: str
    count: int = 1


class FeedIn(BaseModel):
    segment: str
    state: str  # online / offline


class CountFlagIn(BaseModel):
    segment: str
    imbalance: bool = True


class ForceDeviceIn(BaseModel):
    device_code: str
    state: str


# ------------------------------------------------------------------ 读取 / 重置


@router.get("/state")
def get_state(db: Session = Depends(get_db)):
    o = svc.get_current_order(db)
    return serialize_state(db, o)


@router.post("/sim/reset")
def sim_reset(
    body: ResetIn | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    gate_state = body.gate_state if body else "closed"
    o = svc.seed_direction_switch(db, reset=True)
    if gate_state == "open":
        g = svc.dev(o, "GATE_AB")
        g.state = "open"
        g.confirmed_state = "open"
        db.commit()
        db.refresh(o)
    return {"ok": True, "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 方案 / 方向命令


@router.post("/orders/{oid}/strategy")
def choose_strategy(
    oid: int, body: StrategyIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.choose_strategy(db, oid, user, body.strategy, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/request-direction")
def request_direction(
    oid: int, body: DirectionIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.request_direction(db, oid, user, body.target_direction, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 边界设备


@router.post("/orders/{oid}/close-entrances")
def close_entrances(
    oid: int, body: VersionIn | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.close_all_entrances(db, oid, user,
                                body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/reopen-entrances")
def reopen_entrances(
    oid: int, body: VersionIn | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.reopen_entrances(db, oid, user, body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/devices/{code}/act")
def device_act(
    oid: int, code: str, body: DeviceActIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.act_boundary(db, oid, user, code, body.action, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/devices/{code}/manual-confirm")
def device_manual_confirm(
    oid: int, code: str, body: ManualBoundaryIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*REVIEWERS)),
):
    o = svc.manual_confirm_boundary(
        db, oid, user, code, body.state, body.note, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


@router.put("/orders/{oid}/devices/{code}/sim-config")
def device_sim_config(
    oid: int, code: str, body: SimConfigIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.config_device(db, oid, code, body.sim_mode)
    return {"ok": True, "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 清空 / 复核 / 标志


@router.post("/orders/{oid}/segments/{code}/confirm-clear")
def confirm_clear(
    oid: int, code: str, body: NoteVersionIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.confirm_clear(db, oid, user, code,
                          body.note if body else "",
                          body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/segments/{code}/reconcile")
def reconcile(
    oid: int, code: str, body: ReconcileIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*REVIEWERS)),
):
    o = svc.manual_reconcile(db, oid, user, code, body.actual_count,
                             body.note, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/segments/{code}/switch-sign")
def switch_sign(
    oid: int, code: str, body: VersionIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.switch_segment_sign(db, oid, user, code,
                                body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/switch-whole-sign")
def switch_whole_sign(
    oid: int, body: VersionIn | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.switch_whole_sign(db, oid, user,
                              body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/recheck")
def recheck(
    oid: int, body: VersionIn | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*REVIEWERS)),
):
    o = svc.recheck_connection(db, oid, user,
                               body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 取消 / 回切 / 人工终结


@router.post("/orders/{oid}/cancel")
def cancel(
    oid: int, body: CancelIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.cancel_order(db, oid, user, body.reason, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/rollback")
def rollback(
    oid: int, body: VersionIn | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.begin_rollback(db, oid, user, body.expected_version if body else None)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/orders/{oid}/manual-close")
def manual_close(
    oid: int, body: NoteVersionIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*REVIEWERS)),
):
    o = svc.manual_close_order(db, oid, user, body.note, body.expected_version)
    return {"ok": True, "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 指令回执


@router.post("/commands/{cid}/respond")
def respond_command(
    cid: int, body: RespondIn, db: Session = Depends(get_db),
    user: User = Depends(require_roles(*REVIEWERS)),
):
    rcpt, disp = svc.respond_command(
        db, cid, user, body.result, body.note, body.receipt_no)
    o = svc.get_order(db, rcpt.order_id)
    return {"ok": True, "disposition": disp, "receipt_no": rcpt.receipt_no,
            "state": serialize_state(db, o)}


# ------------------------------------------------------------------ 模拟器


@router.post("/sim/advance")
def sim_advance(
    body: AdvanceIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    o, summary = svc.advance_clock(db, o.id, body.minutes)
    return {"ok": True, "summary": summary, "state": serialize_state(db, o)}


@router.post("/sim/vehicle-event")
def sim_vehicle_event(
    body: VehicleEventIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    ev, disp = svc.inject_vehicle_event(db, o.id, body)
    db.refresh(o)
    return {"ok": True, "disposition": disp, "event_id": ev.id,
            "state": serialize_state(db, o)}


@router.post("/sim/drain")
def sim_drain(
    body: DrainIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    summary = svc.drain_next(db, o.id, body.segment, body.count)
    o = svc.get_order(db, o.id)
    return {"ok": True, "summary": summary, "state": serialize_state(db, o)}


@router.post("/sim/feed")
def sim_feed(
    body: FeedIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    o = svc.set_feed_state(db, o.id, body.segment, body.state)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/sim/count-flag")
def sim_count_flag(
    body: CountFlagIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    o = svc.set_count_flag(db, o.id, body.segment, body.imbalance)
    return {"ok": True, "state": serialize_state(db, o)}


@router.post("/sim/device-state")
def sim_device_state(
    body: ForceDeviceIn, db: Session = Depends(get_db),
    _: User = Depends(require_roles(*OPERATORS)),
):
    o = svc.get_current_order(db)
    o = svc.force_device_state(db, o.id, body.device_code, body.state)
    return {"ok": True, "state": serialize_state(db, o)}
