"""把领域对象聚合成前端看板所需的 JSON。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Command,
    ControlItem,
    ControlZone,
    Device,
    Entrance,
    OpeningConfirmation,
    Permit,
    Receipt,
    Road,
    Team,
    User,
    Worker,
    ZoneRef,
)
from .security import ROLE_LABELS
from .services.geometry import (
    chainage_label,
    merge_intervals,
    organize_interval,
)
from .services.workflow import unconfirmed_items, withdraw_blockers

STATUS_LABELS = {
    "draft": "草稿",
    "submitted": "待调度员批准",
    "approved": "已批准·待布控确认",
    "active": "施工中",
    "withdrawn": "班组已撤场·待通车确认",
    "opened": "已恢复通车",
    "rejected": "已驳回",
    "revoked": "许可临时撤销",
}

ITEM_CATEGORY_LABELS = {
    "warning": "警示",
    "isolation": "隔离",
    "entrance_notice": "入口告知",
}


def _dt(v):
    return v.isoformat(timespec="seconds") if v else None


def user_out(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name,
        "role": u.role,
        "role_label": ROLE_LABELS.get(u.role, u.role),
        "team_id": u.team_id,
    }


def _interval_labels(d: dict, *keys):
    for k in keys:
        if k in d and isinstance(d[k], int):
            d[k + "_label"] = chainage_label(d[k])
    return d


def geometry_example() -> dict:
    def pair(ws, we):
        theo, precise = organize_interval(ws, we, "precise")
        _, unit = organize_interval(ws, we, "unit100")
        return theo, precise, unit

    ta, pa, ua = pair(2000, 2400)
    tb, pb, ub = pair(2600, 2900)
    precise_union = merge_intervals([pa, pb])
    unit_union = merge_intervals([ua, ub])
    ent = 1820
    return {
        "padding": 150,
        "unit_m": 100,
        "a": {"work": [2000, 2400], "theoretical": ta.to_dict(),
              "precise": pa.to_dict(), "unit100": ua.to_dict()},
        "b": {"work": [2600, 2900], "theoretical": tb.to_dict(),
              "precise": pb.to_dict(), "unit100": ub.to_dict()},
        "precise_union": [i.to_dict() for i in precise_union],
        "precise_union_length": sum(i.length for i in precise_union),
        "unit100_union": [i.to_dict() for i in unit_union],
        "unit100_union_length": sum(i.length for i in unit_union),
        "precise_shared": [2450, 2550],
        "unit100_shared": [2400, 2600],
        "entrance_1820": {
            "chainage_m": ent,
            "label": chainage_label(ent),
            "precise_included": pa.contains(ent),
            "unit100_included": ua.contains(ent),
            "note": "精确分段起点 1850 > 1820，不纳入；百米外包起点 1800 ≤ 1820，必须告知确认",
        },
    }


def board(db: Session) -> dict:
    road = db.scalar(select(Road).limit(1))
    entrances = (
        db.scalars(select(Entrance).order_by(Entrance.chainage_m)).all()
        if road
        else []
    )
    teams = db.scalars(select(Team).order_by(Team.id)).all()
    permits = db.scalars(select(Permit).order_by(Permit.id)).all()
    zones = db.scalars(select(ControlZone).order_by(ControlZone.start_m)).all()
    devices = db.scalars(select(Device).order_by(Device.id)).all()
    commands = db.scalars(select(Command).order_by(Command.id.desc()).limit(80)).all()
    receipts = db.scalars(select(Receipt).order_by(Receipt.id.desc()).limit(80)).all()
    users = db.scalars(select(User).order_by(User.id)).all()
    openings = db.scalars(select(OpeningConfirmation).order_by(OpeningConfirmation.id)).all()

    user_map = {u.id: u for u in users}
    worker_map = {w.id: w for w in db.scalars(select(Worker)).all()}
    ent_map = {e.id: e for e in entrances}
    device_map = {d.id: d for d in devices}

    # ---------------- permits
    permit_out = []
    opening_by_permit: dict[int, OpeningConfirmation] = {}
    for op in openings:
        for p in op.permits:
            opening_by_permit[p.id] = op

    for p in permits:
        team = db.get(Team, p.team_id)
        missing = unconfirmed_items(db, p) if p.current_revision else []
        wb = withdraw_blockers(db, p) if p.session else None
        op = opening_by_permit.get(p.id)

        current_rev = next(
            (r for r in p.revisions if r.revision_no == p.current_revision), None
        )
        items = []
        if current_rev:
            for it in sorted(current_rev.items, key=lambda x: x.id):
                ent = ent_map.get(it.entrance_id) if it.entrance_id else None
                dev = device_map.get(it.device_id) if it.device_id else None
                confirmer = user_map.get(it.confirmed_by) if it.confirmed_by else None
                items.append(
                    {
                        "id": it.id,
                        "category": it.category,
                        "category_label": ITEM_CATEGORY_LABELS.get(it.category, it.category),
                        "name": it.name,
                        "detail": it.detail,
                        "position_m": it.position_m,
                        "position_label": chainage_label(it.position_m) if it.position_m is not None else None,
                        "entrance": (
                            {"id": ent.id, "code": ent.code, "name": ent.name,
                             "chainage_m": ent.chainage_m}
                            if ent
                            else None
                        ),
                        "device": (
                            {"id": dev.id, "code": dev.code, "status": dev.status,
                             "scope_type": dev.scope_type, "unit_code": dev.unit_code,
                             "sim_mode": dev.sim_mode, "sim_delay_seconds": dev.sim_delay_seconds}
                            if dev
                            else None
                        ),
                        "zone_id": it.zone_id,
                        "required": it.required,
                        "status": it.status,
                        "confirmed_by_name": confirmer.display_name if confirmer else None,
                        "confirmed_at": _dt(it.confirmed_at),
                        "confirm_note": it.confirm_note,
                    }
                )

        session = None
        if p.session:
            s = p.session
            session = {
                "id": s.id,
                "status": s.status,
                "check_in_at": _dt(s.check_in_at),
                "withdraw_at": _dt(s.withdraw_at),
                "presences": [
                    {
                        "id": pr.id,
                        "worker_id": pr.worker_id,
                        "name": worker_map.get(pr.worker_id).name
                        if worker_map.get(pr.worker_id)
                        else str(pr.worker_id),
                        "badge_no": worker_map.get(pr.worker_id).badge_no
                        if worker_map.get(pr.worker_id)
                        else "",
                        "state": pr.state,
                        "check_out_at": _dt(pr.check_out_at),
                    }
                    for pr in s.presences
                ],
                "equipment": [
                    {"id": e.id, "name": e.name, "code": e.code, "state": e.state,
                     "removed_at": _dt(e.removed_at)}
                    for e in s.equipment
                ],
            }

        permit_out.append(
            {
                "id": p.id,
                "code": p.code,
                "title": p.title,
                "road_id": p.road_id,
                "lane_no": p.lane_no,
                "work_start_m": p.work_start_m,
                "work_end_m": p.work_end_m,
                "work_start_label": chainage_label(p.work_start_m),
                "work_end_label": chainage_label(p.work_end_m),
                "work_length_m": p.work_end_m - p.work_start_m,
                "work_start_at": _dt(p.work_start_at),
                "work_end_at": _dt(p.work_end_at),
                "strategy": p.strategy,
                "padding_m": p.padding_m,
                "status": p.status,
                "status_label": STATUS_LABELS.get(p.status, p.status),
                "current_revision": p.current_revision,
                "reject_reason": p.reject_reason,
                "revoke_reason": p.revoke_reason,
                "contact_name": p.contact_name,
                "contact_phone": p.contact_phone,
                "team": {"id": team.id, "name": team.name, "leader_name": team.leader_name}
                if team
                else None,
                "approver_name": user_map.get(p.approver_id).display_name
                if p.approver_id and user_map.get(p.approver_id)
                else None,
                "approved_at": _dt(p.approved_at),
                "revisions": [
                    {
                        "id": r.id,
                        "revision_no": r.revision_no,
                        "strategy": r.strategy,
                        "theoretical_start_m": r.theoretical_start,
                        "theoretical_end_m": r.theoretical_end,
                        "control_start_m": r.control_start,
                        "control_end_m": r.control_end,
                        "theoretical_range": [r.theoretical_start, r.theoretical_end],
                        "control_range": [r.control_start, r.control_end],
                        "control_length_m": r.control_end - r.control_start,
                        "status": r.status,
                        "note": r.note,
                        "created_at": _dt(r.created_at),
                    }
                    for r in p.revisions
                ],
                "items": items,
                "items_total": len(items),
                "items_confirmed": sum(1 for i in items if i["status"] == "confirmed"),
                "missing_controls_count": len(missing),
                "can_check_in": p.status == "approved" and not missing,
                "withdraw_readiness": wb,
                "session": session,
                "opening": (
                    {
                        "id": op.id,
                        "code": op.code,
                        "reviewer_name": user_map.get(op.reviewer_id).display_name
                        if user_map.get(op.reviewer_id)
                        else None,
                        "scope": [op.scope_start_m, op.scope_end_m],
                        "scope_length_m": op.scope_end_m - op.scope_start_m,
                        "revision_snapshot": op.revision_snapshot,
                        "note": op.note,
                        "created_at": _dt(op.created_at),
                        "permit_codes": [x.code for x in op.permits],
                    }
                    if op
                    else None
                ),
            }
        )

    # ---------------- zones
    zone_out = []
    for z in zones:
        active_refs = [r for r in z.refs if r.released_at is None]
        ref_out = []
        all_effective = True
        for r in active_refs:
            p = next((x for x in permits if x.id == r.permit_id), None)
            rev = next((x for x in p.revisions if x.id == r.revision_id), None) if p else None
            rev_items = list(rev.items) if rev else []
            confirmed = sum(1 for i in rev_items if i.required and i.status == "confirmed")
            required_total = sum(1 for i in rev_items if i.required)
            effective = required_total > 0 and confirmed == required_total
            all_effective = all_effective and effective
            ref_out.append(
                {
                    "ref_id": r.id,
                    "permit_id": r.permit_id,
                    "code": p.code if p else str(r.permit_id),
                    "status": p.status if p else None,
                    "status_label": STATUS_LABELS.get(p.status) if p else None,
                    "revision_no": rev.revision_no if rev else None,
                    "confirmed_items": confirmed,
                    "required_items": required_total,
                    "controls_effective": effective,
                }
            )
        zone_out.append(
            {
                "id": z.id,
                "start_m": z.start_m,
                "end_m": z.end_m,
                "length_m": z.end_m - z.start_m,
                "start_label": chainage_label(z.start_m),
                "end_label": chainage_label(z.end_m),
                "status": z.status,
                "actually_controlled": z.status == "active" and all_effective and bool(active_refs),
                "ref_count": len(active_refs),
                "shared": len(active_refs) >= 2,
                "refs": ref_out,
                "released_at": _dt(z.released_at),
            }
        )

    # ---------------- devices / commands / receipts
    device_out = [
        {
            "id": d.id,
            "code": d.code,
            "name": d.name,
            "kind": d.kind,
            "position_m": d.position_m,
            "position_label": chainage_label(d.position_m) if d.position_m is not None else None,
            "entrance_id": d.entrance_id,
            "scope_type": d.scope_type,
            "unit_code": d.unit_code,
            "status": d.status,
            "sim_mode": d.sim_mode,
            "sim_delay_seconds": d.sim_delay_seconds,
        }
        for d in devices
    ]
    command_out = [
        {
            "id": c.id,
            "command_no": c.command_no,
            "permit_id": c.permit_id,
            "revision_no": c.revision_no,
            "item_id": c.item_id,
            "device_id": c.device_id,
            "action": c.action,
            "status": c.status,
            "created_at": _dt(c.created_at),
        }
        for c in commands
    ]
    receipt_out = [
        {
            "id": r.id,
            "receipt_no": r.receipt_no,
            "command_id": r.command_id,
            "permit_id": r.permit_id,
            "revision_no": r.revision_no,
            "device_id": r.device_id,
            "item_id": r.item_id,
            "action": r.action,
            "result": r.result,
            "source": r.source,
            "disposition": r.disposition,
            "note": r.note,
            "created_at": _dt(r.created_at),
        }
        for r in receipts
    ]

    return {
        "road": (
            {
                "id": road.id,
                "code": road.code,
                "name": road.name,
                "direction": road.direction,
                "length_m": road.length_m,
                "lane_count": road.lane_count,
            }
            if road
            else None
        ),
        "entrances": [
            {
                "id": e.id,
                "code": e.code,
                "name": e.name,
                "chainage_m": e.chainage_m,
                "label": chainage_label(e.chainage_m),
                "kind": e.kind,
            }
            for e in entrances
        ],
        "teams": [
            {
                "id": t.id,
                "name": t.name,
                "leader_name": t.leader_name,
                "phone": t.phone,
                "workers": [
                    {"id": w.id, "name": w.name, "badge_no": w.badge_no, "role_title": w.role_title}
                    for w in t.workers
                ],
            }
            for t in teams
        ],
        "users": [user_out(u) for u in users],
        "permits": permit_out,
        "zones": zone_out,
        "devices": device_out,
        "commands": command_out,
        "receipts": receipt_out,
        "geometry_example": geometry_example(),
        "status_labels": STATUS_LABELS,
    }
