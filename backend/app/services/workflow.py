"""业务状态机与所有强制门禁。

关键规则：
1. 审批通过 ≠ 防护完成：签到开工必须当前许可有效且本修订全部必需控制项已确认；
2. 人员未清点退场 / 设备未撤离 -> 不能撤场登记；
3. 仍有其他作业通过共享区段引用防护 -> 不能生成恢复通车确认；
4. 共用防护的多份许可组成联合通车组，由另一名复核员一次确认；
5. 过期修订回执 / 重复回执不得改变任何状态。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Command,
    ControlItem,
    ControlRevision,
    OpeningConfirmation,
    Permit,
    Worker,
    WorkerPresence,
    EquipmentItem,
)
from .geometry import organize_interval
from .planning import assign_item_zones, build_control_checklist
from .receipts import apply_receipt, schedule_auto_response
from .zones import reconcile_zones, sharing_group_permit_ids

ACTIVE_OCCUPY_STATUSES = ("approved", "active", "withdrawn")

EQUIPMENT_TEMPLATE = [
    ("铣刨机", "EQ-MILL"),
    ("沥青摊铺机", "EQ-PAVE"),
    ("双钢轮压路机", "EQ-ROLL1"),
    ("胶轮压路机", "EQ-ROLL2"),
    ("养护工具车", "EQ-TRUCK"),
]


def bad_request(message: str, **extra):
    detail = {"message": message, **extra}
    raise HTTPException(status_code=409, detail=detail)


# ---------------------------------------------------------------- 冲突


def find_work_conflicts(db: Session, permit: Permit) -> list[dict]:
    """同一位置最多封闭一条车道：作业区间重叠即冲突（不分车道）。

    防护区间允许重叠（由此产生共享控制区段）；这里只比较实际作业/封闭区间。
    """
    others = db.scalars(
        select(Permit).where(
            Permit.road_id == permit.road_id,
            Permit.id != permit.id,
            Permit.status.in_(ACTIVE_OCCUPY_STATUSES),
        )
    ).all()
    conflicts = []
    for o in others:
        if permit.work_start_m < o.work_end_m and o.work_start_m < permit.work_end_m:
            conflicts.append(
                {
                    "permit_id": o.id,
                    "code": o.code,
                    "lane_no": o.lane_no,
                    "work_start_m": o.work_start_m,
                    "work_end_m": o.work_end_m,
                    "status": o.status,
                    "reason": (
                        f"与 {o.code} 的作业区间 K{o.work_start_m // 1000}+"
                        f"{o.work_start_m % 1000:03d}–{o.work_end_m // 1000}+"
                        f"{o.work_end_m % 1000:03d} 重叠；同一位置最多封闭一条车道"
                    ),
                }
            )
    return conflicts


# ---------------------------------------------------------------- 批准 / 修订


def approve_permit(db: Session, permit: Permit, user, strategy: str | None = None) -> Permit:
    if permit.status not in ("submitted", "draft"):
        bad_request(f"当前状态 {permit.status} 不能批准")
    conflicts = find_work_conflicts(db, permit)
    if conflicts:
        raise HTTPException(
            status_code=409,
            detail={"message": "作业区间冲突：同一位置最多封闭一条车道，不能批准", "conflicts": conflicts},
        )

    if strategy in ("precise", "unit100"):
        permit.strategy = strategy

    from ..models import Road

    road = db.get(Road, permit.road_id)
    road_length = road.length_m if road else None

    theo, organized = organize_interval(
        permit.work_start_m,
        permit.work_end_m,
        permit.strategy,
        permit.padding_m,
        road_length=road_length,
    )
    rev_no = permit.current_revision + 1
    rev = ControlRevision(
        permit_id=permit.id,
        revision_no=rev_no,
        strategy=permit.strategy,
        theoretical_start=theo.start,
        theoretical_end=theo.end,
        control_start=organized.start,
        control_end=organized.end,
        status="current",
        note="调度员批准，首次生成控制修订",
        created_by=user.id,
    )
    db.add(rev)
    db.flush()

    permit.current_revision = rev_no
    permit.status = "approved"
    permit.approver_id = user.id
    permit.approved_at = datetime.now()

    build_control_checklist(db, permit, rev_no)
    db.flush()
    reconcile_zones(db, permit.road_id)
    assign_item_zones(db, permit, rev_no)
    db.commit()
    db.refresh(permit)
    return permit


def reject_permit(db: Session, permit: Permit, user, reason: str) -> Permit:
    if permit.status not in ("submitted", "draft"):
        bad_request(f"当前状态 {permit.status} 不能驳回")
    permit.status = "rejected"
    permit.reject_reason = reason or "不符合布控条件"
    db.commit()
    db.refresh(permit)
    return permit


def revoke_permit(db: Session, permit: Permit, user, reason: str) -> Permit:
    if permit.status not in ("approved", "active", "withdrawn"):
        bad_request(f"当前状态 {permit.status} 不能临时撤销")
    rev = next(
        (r for r in permit.revisions if r.revision_no == permit.current_revision), None
    )
    if rev is not None:
        rev.status = "cancelled"
        rev.note = (rev.note or "") + f"；临时撤销：{reason}"
    permit.status = "revoked"
    permit.revoke_reason = reason or "调度员临时撤销许可"
    reconcile_zones(db, permit.road_id)
    db.commit()
    db.refresh(permit)
    return permit


def reissue_permit(db: Session, permit: Permit, user, note: str = "") -> Permit:
    """撤销后重新核发：产生新的当前修订，旧回执自动成为 stale。"""
    if permit.status != "revoked":
        bad_request("只有已临时撤销的许可才能重新核发")
    conflicts = find_work_conflicts(db, permit)
    if conflicts:
        raise HTTPException(
            status_code=409,
            detail={"message": "作业区间冲突：同一位置最多封闭一条车道，不能重新核发", "conflicts": conflicts},
        )

    from ..models import Road

    road = db.get(Road, permit.road_id)
    theo, organized = organize_interval(
        permit.work_start_m,
        permit.work_end_m,
        permit.strategy,
        permit.padding_m,
        road_length=road.length_m if road else None,
    )
    rev_no = permit.current_revision + 1
    rev = ControlRevision(
        permit_id=permit.id,
        revision_no=rev_no,
        strategy=permit.strategy,
        theoretical_start=theo.start,
        theoretical_end=theo.end,
        control_start=organized.start,
        control_end=organized.end,
        status="current",
        note=note or "撤销后重新核发，所有控制项须重新确认",
        created_by=user.id,
    )
    db.add(rev)
    db.flush()
    permit.current_revision = rev_no
    # 若已有作业会话且人仍在场，恢复为 active；否则回到 approved 等待开工
    if permit.session is not None and permit.session.status == "on_site":
        permit.status = "active"
    else:
        permit.status = "approved"
    build_control_checklist(db, permit, rev_no)
    db.flush()
    reconcile_zones(db, permit.road_id)
    assign_item_zones(db, permit, rev_no)
    db.commit()
    db.refresh(permit)
    return permit


# ---------------------------------------------------------------- 布控指令 / 确认


def dispatch_item(db: Session, item: ControlItem, user) -> Command:
    permit = db.get(Permit, item.permit_id)
    if permit.status in ("opened", "rejected"):
        bad_request("许可已终结，不能下发布控指令")
    if permit.current_revision != item.revision.revision_no:
        bad_request("该条目属于过期控制修订，请使用最新修订的清单")

    cmd = Command(
        command_no=f"CMD-{uuid.uuid4().hex[:12].upper()}",
        permit_id=permit.id,
        revision_no=permit.current_revision,
        item_id=item.id,
        device_id=item.device_id,
        action="deploy",
        status="pending",
    )
    db.add(cmd)
    if item.device_id:
        from ..models import Device

        device = db.get(Device, item.device_id)
        if device:
            device.status = "ordered"
            mode, delay = device.sim_mode, device.sim_delay_seconds
        else:
            mode, delay = "manual", 0
    else:
        mode, delay = "manual", 0
    db.commit()
    db.refresh(cmd)

    if mode in ("auto_success", "auto_reject"):
        schedule_auto_response(cmd.id, delay, mode)
    return cmd


def manual_confirm_item(db: Session, item: ControlItem, user, note: str):
    permit = db.get(Permit, item.permit_id)
    if permit.current_revision != item.revision.revision_no:
        bad_request("不能确认过期修订的条目")
    receipt, disposition, _ = apply_receipt(
        db,
        permit_id=permit.id,
        revision_no=permit.current_revision,
        action="deploy",
        result="confirmed",
        receipt_no=f"MANUAL-{item.id}-R{permit.current_revision}-{uuid.uuid4().hex[:8].upper()}",
        item_id=item.id,
        device_id=item.device_id,
        source="field-manual",
        note=note or "现场员逐项核对后人工确认",
    )
    if item:
        item.confirmed_by = user.id
        if note:
            item.confirm_note = note
        db.commit()
    return receipt, disposition


# ---------------------------------------------------------------- 开工门禁


def unconfirmed_items(db: Session, permit: Permit) -> list[ControlItem]:
    if permit.current_revision == 0:
        return []
    rev = next(r for r in permit.revisions if r.revision_no == permit.current_revision)
    return [
        i
        for i in rev.items
        if i.required and i.status != "confirmed"
    ]


def check_in(db: Session, permit: Permit, user, worker_ids: list[int] | None):
    if permit.status != "approved":
        bad_request(
            f"只有已批准且布控待开工的许可可以签到（当前：{permit.status}）；"
            "许可临时撤销时禁止开工"
        )
    missing = unconfirmed_items(db, permit)
    if missing:
        items = [
            {
                "item_id": i.id,
                "category": i.category,
                "name": i.name,
                "status": i.status,
            }
            for i in missing
        ]
        raise HTTPException(
            status_code=409,
            detail={
                "message": "当前许可所需控制尚未全部确认生效，不能签到开工",
                "missing_controls": items,
            },
        )

    team_id = permit.team_id
    workers = list(db.scalars(select(Worker).where(Worker.team_id == team_id)).all())
    chosen = set(worker_ids) if worker_ids is not None else {w.id for w in workers}
    if not chosen:
        bad_request("签到人员不能为空")

    session = permit.session
    if session is None:
        from ..models import WorkSession

        session = WorkSession(
            permit_id=permit.id, team_id=team_id, check_in_by=user.id, status="on_site"
        )
        db.add(session)
        db.flush()
        for wid in chosen:
            db.add(WorkerPresence(session_id=session.id, worker_id=wid, state="on_site"))
        for name, code in EQUIPMENT_TEMPLATE:
            db.add(EquipmentItem(session_id=session.id, name=name, code=code, state="on_site"))
    else:
        # 重新进场：把所选人员置为在场
        for p in session.presences:
            if p.worker_id in chosen:
                p.state = "on_site"
                p.check_out_at = None
        session.status = "on_site"
        session.withdraw_at = None

    permit.status = "active"
    db.commit()
    db.refresh(permit)
    return permit.session


# ---------------------------------------------------------------- 清点 / 撤场


def withdraw_blockers(db: Session, permit: Permit) -> dict:
    session = permit.session
    if session is None:
        return {
            "can_withdraw": False,
            "has_session": False,
            "people_on_site": [],
            "equipment_on_site": [],
            "message": "尚无开工签到记录",
        }
    people = []
    for p in session.presences:
        if p.state == "on_site":
            w = db.get(Worker, p.worker_id)
            people.append(
                {"presence_id": p.id, "worker_id": p.worker_id, "name": w.name if w else str(p.worker_id)}
            )
    equipment = [
        {"equipment_id": e.id, "name": e.name, "code": e.code}
        for e in session.equipment
        if e.state == "on_site"
    ]
    return {
        "can_withdraw": not people and not equipment and session.status == "on_site",
        "has_session": True,
        "session_status": session.status,
        "people_on_site": people,
        "equipment_on_site": equipment,
        "message": (
            "人员或设备尚未清场" if (people or equipment) else "人员设备均已清点撤离"
        ),
    }


def withdraw(db: Session, permit: Permit, user):
    if permit.status != "active" or permit.session is None:
        bad_request(f"当前状态 {permit.status} 不能登记撤场（需先签到开工）")
    blockers = withdraw_blockers(db, permit)
    if not blockers["can_withdraw"]:
        raise HTTPException(
            status_code=409,
            detail={"message": "人员未清点退场或设备未撤离，不能登记撤场", **blockers},
        )
    permit.session.status = "withdrawn"
    permit.session.withdraw_at = datetime.now()
    permit.session.withdraw_by = user.id
    permit.status = "withdrawn"
    db.commit()
    db.refresh(permit)
    return permit


# ---------------------------------------------------------------- 联合通车确认


def opening_precheck(db: Session, anchor: Permit) -> dict:
    group_ids = sharing_group_permit_ids(db, anchor.id)
    group = []
    all_clear = True
    for pid in sorted(group_ids):
        p = db.get(Permit, pid)
        wb = withdraw_blockers(db, p)
        item_missing = [
            {"item_id": i.id, "name": i.name, "category": i.category}
            for i in unconfirmed_items(db, p)
        ]
        is_withdrawn = p.status == "withdrawn"
        # 撤场登记后 session 已是 withdrawn，这里只核对“无人在场、无设备未撤”
        own_clear = not wb["people_on_site"] and not wb["equipment_on_site"]
        can = is_withdrawn and own_clear and not item_missing
        all_clear = all_clear and can
        group.append(
            {
                "permit_id": p.id,
                "code": p.code,
                "title": p.title,
                "status": p.status,
                "lane_no": p.lane_no,
                "is_anchor": p.id == anchor.id,
                "is_withdrawn": is_withdrawn,
                "can_open": can,
                "people_on_site": wb["people_on_site"],
                "equipment_on_site": wb["equipment_on_site"],
                "missing_controls": item_missing,
                "required_action": _required_action(p, wb, item_missing),
            }
        )

    # 共享区段（组内 >=2 份许可同时有效引用）
    from ..models import ZoneRef, ControlZone

    shared_zones = []
    if group_ids:
        refs = list(
            db.scalars(
                select(ZoneRef).where(
                    ZoneRef.permit_id.in_(group_ids),
                    ZoneRef.released_at.is_(None),
                )
            ).all()
        )
        by_zone: dict[int, set[int]] = {}
        for r in refs:
            by_zone.setdefault(r.zone_id, set()).add(r.permit_id)
        for zid, pids in by_zone.items():
            if len(pids) >= 2:
                z = db.get(ControlZone, zid)
                shared_zones.append(
                    {
                        "zone_id": zid,
                        "start_m": z.start_m,
                        "end_m": z.end_m,
                        "permit_ids": sorted(pids),
                        "permit_codes": [db.get(Permit, i).code for i in sorted(pids)],
                    }
                )
        shared_zones.sort(key=lambda z: z["start_m"])

    revs = [
        next(r for r in p.revisions if r.revision_no == p.current_revision)
        for p in [db.get(Permit, pid) for pid in group_ids]
        if p.current_revision > 0
        and any(r.revision_no == p.current_revision and r.status == "current" for r in p.revisions)
    ]
    scope = None
    if revs:
        scope = {
            "start_m": min(r.control_start for r in revs),
            "end_m": max(r.control_end for r in revs),
        }
        scope["length"] = scope["end_m"] - scope["start_m"]

    return {
        "anchor_permit_id": anchor.id,
        "can_open": all_clear,
        "group": group,
        "shared_zones": shared_zones,
        "scope": scope,
        "message": (
            "联合通车条件已满足，可由复核员签发恢复通车确认"
            if all_clear
            else "联合通车组内仍有许可未完成撤场/清点，暂不能生成恢复通车确认"
        ),
    }


def _required_action(p: Permit, wb: dict, missing_items: list) -> str:
    if p.status == "active":
        if wb["people_on_site"]:
            names = "、".join(x["name"] for x in wb["people_on_site"])
            return f"班组须先完成人员清点退场（仍在场：{names}）"
        if wb["equipment_on_site"]:
            return "班组须先登记全部施工设备撤离"
        return "班组须提交撤场登记"
    if p.status == "approved":
        if missing_items:
            return "现场员须完成全部布控与入口告知确认，班组随后签到开工并撤场"
        return "班组须签到开工并完成撤场"
    if p.status == "revoked":
        return "调度员须重新核发许可并重新确认控制"
    if p.status == "withdrawn":
        return "等待复核员签发联合恢复通车确认"
    if p.status == "opened":
        return "已通车"
    return f"许可状态 {p.status}，暂不具备通车条件"


def issue_opening(db: Session, anchor: Permit, reviewer, note: str) -> OpeningConfirmation:
    pre = opening_precheck(db, anchor)
    if not pre["can_open"]:
        raise HTTPException(
            status_code=409,
            detail={"message": pre["message"], "precheck": pre},
        )

    # “另一名复核员”：复核人不得是组内任一许可的批准人
    group_permits = [db.get(Permit, g["permit_id"]) for g in pre["group"]]
    approver_ids = {p.approver_id for p in group_permits if p.approver_id}
    if reviewer.id in approver_ids:
        bad_request("复核员必须是另一名人员，不能由批准该许可的调度员自行复核通车")

    scope = pre["scope"] or {"start_m": 0, "end_m": 0}
    op = OpeningConfirmation(
        code=f"TK-{uuid.uuid4().hex[:8].upper()}",
        reviewer_id=reviewer.id,
        scope_start_m=scope["start_m"],
        scope_end_m=scope["end_m"],
        revision_snapshot=";".join(
            f"{p.code}#R{p.current_revision}" for p in group_permits
        ),
        note=note or "依据现场布控/撤场回执复核，同意恢复通车",
    )
    db.add(op)
    op.permits = group_permits
    db.flush()

    now = datetime.now()
    for p in group_permits:
        p.status = "opened"
        # 下发防护设备解除指令（共享区段此时已无组外引用之外的引用；
        # 若仍有组外引用，precheck 的连通组会把它一并纳入，因此这里整组释放）
        rev = next(r for r in p.revisions if r.revision_no == p.current_revision)
        for item in rev.items:
            if item.device_id and item.status in ("confirmed", "failed", "pending"):
                from ..models import Device

                device = db.get(Device, item.device_id)
                if device and device.status != "removed":
                    cmd = Command(
                        command_no=f"CMD-{uuid.uuid4().hex[:12].upper()}",
                        permit_id=p.id,
                        revision_no=p.current_revision,
                        item_id=item.id,
                        device_id=device.id,
                        action="remove",
                        status="pending",
                    )
                    db.add(cmd)
                    device.status = "removing"
                    db.flush()
                    if device.sim_mode in ("auto_success", "auto_reject"):
                        schedule_auto_response(cmd.id, device.sim_delay_seconds, device.sim_mode)

    reconcile_zones(db, anchor.road_id)
    db.commit()
    db.refresh(op)
    return op
