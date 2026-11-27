"""方向切换办理的 JSON 聚合：请求/现场方向、各段占用依据、门/入口状态、
阻塞项与“下一条允许的控制动作”。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import DsOrder, User
from .services.direction import (
    DIRECTION_LABELS,
    DIRECTION_SHORT,
    INTEGRITY_LABELS,
    OCCUPANCY_LABELS,
    STATUS_LABELS,
    clear_is_valid,
    dev,
    direction_condition_missing,
    entrance_for,
    seg,
    sign_pending_command,
)


def _dt(v):
    return v.isoformat(timespec="seconds") if v else None


def _action(key: str, label: str, desc: str = "", tone: str = "primary", **params):
    return {"key": key, "label": label, "desc": desc, "tone": tone, "params": params}


def derive_blockers(o: DsOrder) -> list[dict]:
    blockers: list[dict] = []

    for s in o.segments:
        if s.occupancy_state == "unknown":
            recoveries = [
                {"key": "reconcile_" + s.code, "label": f"人工复核清点 {s.code} 段"},
            ]
            if s.integrity in ("gap", "offline"):
                recoveries.insert(0, {"key": "backfill_" + s.code,
                                      "label": "补传缺失/断联期间事件"})
            if s.ledger_balance and s.ledger_balance > 0:
                recoveries.insert(0, {"key": "drain_" + s.code,
                                      "label": f"继续清空（台账结存 {s.ledger_balance}）"})
            blockers.append({
                "code": "occupancy_unknown",
                "severity": "danger",
                "segment": s.code,
                "title": f"{s.code} 段占用未知：{INTEGRITY_LABELS.get(s.integrity, s.integrity)}",
                "detail": "按安全互锁，该段保持未知，不会因等待超时自动归零；"
                          "须补传事件、继续清空或人工复核清点后才能判空。",
                "recoveries": recoveries,
            })
        elif s.clear_status == "overturned":
            blockers.append({
                "code": "clear_overturned",
                "severity": "danger",
                "segment": s.code,
                "title": f"{s.code} 段清空确认已被推翻",
                "detail": s.overturn_reason or "出现新的占用事实",
                "recoveries": [
                    {"key": "drain_" + s.code, "label": "继续清空"},
                    {"key": "reconcile_" + s.code, "label": "人工复核清点"},
                ],
            })

    gate = dev(o, "GATE_AB")
    # 段间门只在分段方案里是不可或缺的隔离边界；整条方案不依赖它
    if o.strategy != "whole" and (gate.state == "fault" or gate.last_result == "rejected"):
        blockers.append({
            "code": "gate_close_failed",
            "severity": "danger",
            "device": "GATE_AB",
            "title": "段间隔离门关闭失败 / 故障",
            "detail": gate.last_note or "分段方案的隔离边界未落实，不能逐段反向。",
            "recoveries": [
                {"key": "retry_gate", "label": "排除后重试关门"},
                {"key": "manual_gate", "label": "人工现场确认门已关闭"},
                {"key": "fallback_whole", "label": "改用整条统一切换（不依赖分段隔离）"},
            ],
        })

    for code in ("A", "B"):
        sd = dev(o, f"SIGN_{code}")
        if sd.state == "fault":
            blockers.append({
                "code": "sign_failed",
                "severity": "danger",
                "segment": code,
                "device": f"SIGN_{code}",
                "title": f"{code} 段方向标志切换失败",
                "detail": sd.last_note or "模拟标志未确认，现场方向保持原值。",
                "recoveries": [
                    {"key": f"switch_sign_{code}", "label": f"重新下发 {code} 段标志切换"},
                ],
            })

    return blockers


def _clear_step(o: DsOrder, code: str):
    """返回某段在“核实清空”阶梯上的下一条动作；无需动作返回 None。"""
    s = seg(o, code)
    if s.occupancy_state == "unknown":
        return _action(
            f"reconcile_{code}", f"{code} 段占用未知：人工复核 / 补传",
            f"{INTEGRITY_LABELS.get(s.integrity)}；不能判空，请先恢复依据或人工清点。",
            tone="danger", segment=code, integrity=s.integrity,
        )
    if s.occupancy_state == "occupied":
        return _action(
            f"drain_{code}", f"模拟继续清空 {code} 段（{s.inside_count} 辆未驶离）",
            "入口已关闭，段内车辆按原方向驶离；可连续模拟直到台账为 0。",
            tone="amber", segment=code,
        )
    if not clear_is_valid(o, s):
        return _action(
            f"confirm_clear_{code}", f"核实并确认 {code} 段已清空",
            "台账已平衡为 0 且入口实际关闭，值守员做最终清空确认。",
            tone="primary", segment=code,
        )
    return None


def derive_next_action(o: DsOrder) -> dict | None:
    # ---------- 终结 / 取消态
    if o.status == "completed":
        return _action("done", "方向切换已完成并恢复通车", tone="success")
    if o.status == "closed_manual":
        return _action("done_manual", "已转人工复核终结", tone="slate")
    if o.status == "canceled_hold":
        return _action(
            "safe_rollback", "发起安全回切办理（重走互锁恢复原方向）",
            "取消不会回滚现场方向；也可由复核员人工复核后终结。",
            tone="amber",
        )

    # ---------- 未选边界方案
    if not o.strategy:
        return {
            "key": "choose_strategy",
            "label": "先选择边界控制方案",
            "desc": "整条切换阶段少但空段支路也等待；分段切换可第 1 分钟恢复 B 支路，"
                    "但必须守住段间门互锁并在联通前复核两边方向。",
            "tone": "primary",
            "choices": [
                {"key": "choose_whole", "strategy": "whole",
                 "label": "整条统一切换（第 6 分钟恢复）"},
                {"key": "choose_segmented", "strategy": "segmented",
                 "label": "分段切换（第 1 分钟 B 支路 / 第 6 分钟全线）"},
            ],
        }

    # ---------- 设备故障优先：给可执行恢复（段间门仅分段方案依赖）
    gate = dev(o, "GATE_AB")
    if o.strategy == "segmented" and gate.state == "fault":
        return _action("retry_gate", "段间门关闭失败：重试 / 人工确认 / 改整条",
                       "分段隔离边界未落实。", tone="danger")
    for code in ("A", "B"):
        if dev(o, f"SIGN_{code}").state == "fault":
            return _action(f"switch_sign_{code}", f"重试 {code} 段方向标志切换",
                           "上次切换被拒，现场仍为原确认方向。", tone="danger")

    # ---------- 第一步：两端入口实际关闭
    not_closed = [c for c in ("ENT_A", "ENT_B") if dev(o, c).confirmed_state != "closed"]
    if not_closed:
        if len(not_closed) == 2:
            return _action("close_entrances", "关闭两端入口并取得实际关闭确认",
                           "入口禁行是互锁第一步；关闭后已在段内车辆仍按原方向驶离。")
        c = not_closed[0]
        return _action(f"act_{c}_close", f"关闭并确认 {dev(o, c).name}", tone="primary",
                       device=c, act="close")

    target = o.requested_direction

    if o.strategy == "whole":
        # 两段都要清空确认
        for code in ("A", "B"):
            step = _clear_step(o, code)
            if step:
                return step
        # 若 B 支路此前在分段尝试中开过，整条/回切前必须先重新封闭
        if dev(o, "BR_B").confirmed_state != "closed":
            return _action("close_branch_B", "重新封闭 B 段独立支路门",
                           "B 段反向之前，独立支路也必须处于隔离关闭状态。",
                           tone="amber", device="BR_B", act="close")
        # 统一切换标志
        pending = [c for c in ("A", "B") if sign_pending_command(o, c)]
        not_switched = [c for c in ("A", "B") if seg(o, c).field_direction != target]
        if not_switched:
            if pending:
                return _action("advance_clock", "等待 / 推进 1 分钟以取得标志切换确认",
                               "方向标志切换每次需 1 分钟获得确认。", tone="amber")
            missing = {c: direction_condition_missing(o, seg(o, c)) for c in not_switched}
            return _action("switch_whole_sign", "统一下发 A+B 方向标志切换",
                           "两段均已入口关闭、核实为空、隔离落实。", tone="primary",
                           missing=missing)
        # 重新开放两端入口
        not_open = [c for c in ("ENT_A", "ENT_B") if dev(o, c).confirmed_state != "open"]
        if not_open:
            return _action("reopen_entrances", "按新方向重新开放两端入口，完成办理",
                           "现场方向已确认一致。", tone="success")
        return _action("done", "等待办理完成归档", tone="success")

    # ---------------- segmented 分段方案
    # 隔离门必须关闭确认
    if gate.confirmed_state != "closed":
        return _action("close_gate", "关闭并确认 A–B 段间隔离门",
                       "分段切换的隔离边界；若关闭失败可人工确认或改整条方案。",
                       tone="primary", device="GATE_AB", act="close")

    # B 先清空确认
    step = _clear_step(o, "B")
    if step:
        return step

    # B 先反向
    b = seg(o, "B")
    if b.field_direction != target:
        if sign_pending_command(o, "B"):
            return _action("advance_clock", "推进 1 分钟取得 B 标志确认（第 1 分钟）",
                           "B 标志切换需 1 分钟确认。", tone="amber")
        return _action("switch_sign_B", "下发 B 段方向标志切换",
                       "B 已空、入口与段间门/支路门均关闭，可先反向。", tone="primary")

    # 第 1 分钟：开放 B 独立支路
    if dev(o, "BR_B").confirmed_state != "open":
        return _action("open_branch_B", "开放 B 段独立支路，恢复局部服务（第 1 分钟）",
                       "B 已反向且与 A 隔离，支路可先行恢复。", tone="success",
                       device="BR_B", act="open")

    # A 继续清空 / 确认
    step = _clear_step(o, "A")
    if step:
        return step

    # A 反向
    a = seg(o, "A")
    if a.field_direction != target:
        if sign_pending_command(o, "A"):
            return _action("advance_clock", "推进 1 分钟取得 A 标志确认",
                           "A 标志切换需 1 分钟确认。", tone="amber")
        return _action("switch_sign_A", "下发 A 段方向标志切换",
                       "A 已核实清空，入口与段间门关闭，可反向。", tone="primary")

    # 联通前重新核对两边方向
    if not o.connection_rechecked:
        return _action("recheck_connection", "联通前重新核对 A/B 两边方向",
                       "两段均已反向，开门前必须再次确认方向一致。", tone="primary")

    # 开段间门
    if gate.confirmed_state != "open":
        return _action("open_gate", "开启段间隔离门，全线联通（第 6 分钟）",
                       "两边方向一致且已复核。", tone="success",
                       device="GATE_AB", act="open")

    # 重新开放两端入口
    if any(dev(o, c).confirmed_state != "open" for c in ("ENT_A", "ENT_B")):
        return _action("reopen_entrances", "按新方向重新开放两端入口，完成办理",
                       "全线已联通。", tone="success")

    return _action("done", "方向切换完成", tone="success")


def serialize_state(db: Session, o: DsOrder) -> dict:
    user_ids = {
        x for x in [
            *(s.clear_confirmed_by for s in o.segments),
            *(s.manual_by for s in o.segments),
            o.canceled_by, o.manual_by, o.created_by,
        ] if x
    }
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} \
        if user_ids else {}

    def uname(uid):
        return users[uid].display_name if uid and uid in users else None

    segments = []
    for s in sorted(o.segments, key=lambda x: x.position):
        pending_sign = sign_pending_command(o, s.code)
        segments.append({
            "id": s.id,
            "code": s.code,
            "name": s.name,
            "position": s.position,
            "chainage": [s.chainage_start_m, s.chainage_end_m],
            "chainage_label": f"K{s.chainage_start_m // 1000}+{s.chainage_start_m % 1000:03d}"
                              f"–K{s.chainage_end_m // 1000}+{s.chainage_end_m % 1000:03d}",
            "field_direction": s.field_direction,
            "field_direction_label": DIRECTION_LABELS.get(s.field_direction, s.field_direction),
            "field_direction_short": DIRECTION_SHORT.get(s.field_direction, s.field_direction),
            "sign_pending": bool(pending_sign),
            "sign_ready_at_min": pending_sign.ready_at_min if pending_sign else None,
            "feed_state": s.feed_state,
            "integrity": s.integrity,
            "integrity_label": INTEGRITY_LABELS.get(s.integrity, s.integrity),
            "occupancy_state": s.occupancy_state,
            "occupancy_label": OCCUPANCY_LABELS.get(s.occupancy_state, s.occupancy_state),
            "inside_count": s.inside_count,
            "ledger_balance": s.ledger_balance,
            "entry_count": s.entry_count,
            "exit_count": s.exit_count,
            "seq_max": s.seq_max,
            "basis": s.basis,
            "manual_valid": s.manual_valid,
            "manual_base_count": s.manual_base_count,
            "manual_note": s.manual_note,
            "manual_by_name": uname(s.manual_by),
            "manual_at_min": s.manual_at_min,
            "clear_status": s.clear_status,
            "clear_valid": clear_is_valid(o, s),
            "clear_phase": s.clear_phase,
            "clear_confirmed_by_name": uname(s.clear_confirmed_by),
            "clear_confirmed_at_min": s.clear_confirmed_at_min,
            "clear_basis": s.clear_basis,
            "overturn_reason": s.overturn_reason,
            "overturned_at_min": s.overturned_at_min,
            "switch_missing": direction_condition_missing(o, s),
            "entrance_code": "ENT_A" if s.code == "A" else "ENT_B",
        })

    devices = [{
        "id": d.id,
        "code": d.code,
        "name": d.name,
        "kind": d.kind,
        "scope": d.scope,
        "state": d.state,
        "confirmed_state": d.confirmed_state,
        "pending": d.pending,
        "sim_mode": d.sim_mode,
        "last_result": d.last_result,
        "last_note": d.last_note,
    } for d in o.devices]

    events = [{
        "id": e.id,
        "segment": e.segment_code,
        "seq": e.seq,
        "phase": e.phase,
        "kind": e.kind,
        "at_min": e.at_min,
        "vehicle_ref": e.vehicle_ref,
        "disposition": e.disposition,
        "source": e.source,
        "note": e.note,
        "planned_exit_min": e.planned_exit_min,
        "created_at": _dt(e.created_at),
    } for e in sorted(o.events, key=lambda x: x.id, reverse=True)]

    commands = [{
        "id": c.id,
        "command_no": c.command_no,
        "phase": c.phase,
        "current_phase": o.phase,
        "is_stale_phase": c.phase != o.phase,
        "device_code": c.device_code,
        "segment": c.segment_code,
        "action": c.action,
        "payload": c.payload,
        "status": c.status,
        "result": c.result,
        "ready_at_min": c.ready_at_min,
        "created_at": _dt(c.created_at),
    } for c in sorted(o.commands, key=lambda x: x.id, reverse=True)[:40]]

    receipts = _recent_receipts(db, o.id)

    logs = [{
        "id": lg.id,
        "at_min": lg.at_min,
        "level": lg.level,
        "event": lg.event,
        "message": lg.message,
        "actor": lg.actor_name,
        "created_at": _dt(lg.created_at),
    } for lg in sorted(o.logs, key=lambda x: x.id, reverse=True)[:80]]

    blockers = derive_blockers(o)
    next_action = derive_next_action(o)

    return {
        "order": {
            "id": o.id,
            "code": o.code,
            "title": o.title,
            "permit_code": o.permit_code,
            "status": o.status,
            "status_label": STATUS_LABELS.get(o.status, o.status),
            "strategy": o.strategy,
            "original_direction": o.original_direction,
            "requested_direction": o.requested_direction,
            "requested_direction_label": DIRECTION_LABELS.get(
                o.requested_direction, o.requested_direction),
            "requested_direction_short": DIRECTION_SHORT.get(
                o.requested_direction, o.requested_direction),
            "version": o.version,
            "phase": o.phase,
            "clock_min": o.clock_min,
            "connection_rechecked": o.connection_rechecked,
            "connection_recheck_at_min": o.connection_recheck_at_min,
            "branch_service_at_min": o.branch_service_at_min,
            "full_connected_at_min": o.full_connected_at_min,
            "completed_at_min": o.completed_at_min,
            "canceled_at_min": o.canceled_at_min,
            "cancel_reason": o.cancel_reason,
            "canceled_by_name": uname(o.canceled_by),
            "manual_closed_at_min": o.manual_closed_at_min,
            "manual_note": o.manual_note,
            "manual_by_name": uname(o.manual_by),
        },
        "directions": {
            "requested": o.requested_direction,
            "A_confirmed": seg(o, "A").field_direction,
            "B_confirmed": seg(o, "B").field_direction,
            "match": seg(o, "A").field_direction == seg(o, "B").field_direction,
        },
        "segments": segments,
        "devices": devices,
        "events": events,
        "commands": commands,
        "receipts": receipts,
        "logs": logs,
        "blockers": blockers,
        "next_action": next_action,
        "timing_example": {
            "a_initial_vehicles": 2,
            "a_all_clear_min": 5,
            "sign_confirm_min": 1,
            "whole_recover_min": 6,
            "segmented_branch_min": 1,
            "segmented_full_min": 6,
        },
    }


def _recent_receipts(db: Session, order_id: int, limit: int = 40) -> list[dict]:
    from .models import DsReceipt
    rows = db.scalars(
        select(DsReceipt).where(DsReceipt.order_id == order_id)
        .order_by(DsReceipt.id.desc()).limit(limit)
    ).all()
    return [{
        "id": r.id,
        "receipt_no": r.receipt_no,
        "phase": r.phase,
        "device_code": r.device_code,
        "segment": r.segment_code,
        "action": r.action,
        "result": r.result,
        "disposition": r.disposition,
        "source": r.source,
        "note": r.note,
        "created_at": _dt(r.created_at),
    } for r in rows]
