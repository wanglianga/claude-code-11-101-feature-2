"""方向切换办理：A/B 可隔离车道段的完整互锁状态机（全虚构模拟）。

核心安全约束（对应题目）：
1. 不能只改许可方向字段；必须依次完成 入口实际关闭 → 段核实为空(清空确认)
   → 隔离边界落实 → 方向标志切换(1 分钟确认) → 重新开放。
2. 不允许用一个“总剩余车辆数”替代各段状态：A/B 各自维护事件台账、
   序号连续性、链路状态、计数平衡与占用结论。
3. 车辆事件缺号(gap)/计数不平(imbalance)/断联(offline) 时该段保持 unknown，
   绝不靠超时归零；只能补传 / 继续清空 / 人工复核清点来恢复。
4. phase 栅栏：清空被推翻、操作员取消、安全回切都会推进 phase；
   旧阶段的入车、标志、门回执晚到一律 disposition=stale_phase，只留痕，
   不能越过当前互锁。历史事件/日志追加写，取消或回滚都不删除。
5. version 乐观锁：两人同时基于同一 version 下发相反方向命令时，
   行锁串行 + 版本校验保证只有一个成功，另一个 409 version_conflict。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    DsCommand,
    DsDevice,
    DsLog,
    DsOrder,
    DsReceipt,
    DsSegment,
    DsVehicleEvent,
    User,
)

# 方向：east = A(西)→门→B(东)；west = B→门→A，场景初始原方向
EAST = "east"
WEST = "west"
OPPOSITE = {EAST: WEST, WEST: EAST}

DIRECTION_LABELS = {
    EAST: "东向 A → 段间门 → B",
    WEST: "西向 B → 段间门 → A（原方向）",
}
DIRECTION_SHORT = {EAST: "东向(A→B)", WEST: "西向(B→A·原向)"}

INTEGRITY_LABELS = {
    "ok": "台账连续平衡",
    "gap": "事件缺号",
    "imbalance": "计数不平",
    "offline": "检测器断联",
}
OCCUPANCY_LABELS = {
    "occupied": "有车·未清空",
    "empty_detected": "台账为空·待清空确认",
    "unknown": "未知·禁止判空",
}
STATUS_LABELS = {
    "draft": "待选择边界方案",
    "active": "方向切换办理中",
    "completed": "已按新方向恢复",
    "canceled_hold": "已取消办理·现场保持",
    "rolling_back": "安全回切办理中",
    "closed_manual": "已转人工复核终结",
}

ORDER_CODE = "FX-DIR-01"

SEGMENT_SPEC = [
    {
        "code": "A",
        "name": "A 段（西侧可隔离车道段）",
        "position": 0,
        "start": 2000,
        "end": 2500,
    },
    {
        "code": "B",
        "name": "B 段（东侧可隔离车道段，含独立支路）",
        "position": 1,
        "start": 2500,
        "end": 3000,
    },
]

DEVICE_SPEC = [
    ("ENT_A", "西端入口（A 外端）", "entrance", "A", "open", "open"),
    ("ENT_B", "东端入口（B 外端）", "entrance", "B", "open", "open"),
    ("GATE_AB", "A–B 段间隔离门", "gate", "AB", "closed", "closed"),
    ("BR_B", "B 段独立支路门", "branch", "B", "closed", "closed"),
    ("SIGN_A", "A 段方向标志", "sign", "A", WEST, WEST),
    ("SIGN_B", "B 段方向标志", "sign", "B", WEST, WEST),
]

# 题面算例常量（模拟分钟）
A_EXIT_PLAN = {1: 3, 2: 5}  # A 段初始两车分别在第 3、5 分钟驶离
SIGN_CONFIRM_MIN = 1


# ---------------------------------------------------------------- 基础工具


def conflict(message: str, code: str | None = None, **extra):
    detail = {"message": message}
    if code:
        detail["code"] = code
    detail.update(extra)
    raise HTTPException(status_code=409, detail=detail)


def add_log(
    db: Session,
    o: DsOrder,
    message: str,
    *,
    level: str = "info",
    event: str = "",
    actor: str = "系统",
    at_min: int | None = None,
) -> DsLog:
    log = DsLog(
        order_id=o.id,
        at_min=o.clock_min if at_min is None else at_min,
        level=level,
        event=event,
        message=message,
        actor_name=actor,
    )
    db.add(log)
    return log


def get_order(db: Session, order_id: int) -> DsOrder:
    o = db.get(DsOrder, order_id)
    if o is None:
        raise HTTPException(status_code=404, detail="方向切换办理单不存在")
    return o


def get_current_order(db: Session) -> DsOrder:
    o = db.scalar(select(DsOrder).order_by(DsOrder.id.asc()).limit(1))
    if o is None:
        # 兜底：正常启动 / 测试种子都会创建；这里保证接口可用
        o = seed_direction_switch(db)
    return o


def lock_order(db: Session, order_id: int, expected_version: int | None) -> DsOrder:
    """行锁 + 乐观版本校验，串行化“同时相反命令”等并发修改。"""
    o = db.scalar(
        select(DsOrder).where(DsOrder.id == order_id).with_for_update()
    )
    if o is None:
        raise HTTPException(status_code=404, detail="方向切换办理单不存在")
    if expected_version is not None and expected_version != o.version:
        conflict(
            "办理单已被其他人更新（可能刚下发了相反方向命令），请刷新态势后基于最新版本操作",
            code="version_conflict",
            expected_version=expected_version,
            current_version=o.version,
            requested_direction=o.requested_direction,
            status=o.status,
        )
    return o


def require_live(o: DsOrder) -> None:
    if o.status == "completed":
        conflict("该办理单已完成恢复通车；如需再次反向，请新建办理", code="terminal")
    if o.status == "closed_manual":
        conflict("该办理单已转人工复核并终结，不能再下发自动控制", code="terminal")
    if o.status == "canceled_hold":
        conflict(
            "办理已取消且现场保持在已确认状态；请先执行“安全回切办理”或“人工复核终结”",
            code="canceled_hold",
        )


def seg(o: DsOrder, code: str) -> DsSegment:
    return next(s for s in o.segments if s.code == code)


def dev(o: DsOrder, code: str) -> DsDevice:
    return next(d for d in o.devices if d.code == code)


def entrance_for(o: DsOrder, seg_code: str) -> DsDevice:
    return dev(o, "ENT_A" if seg_code == "A" else "ENT_B")


def sign_pending_command(o: DsOrder, seg_code: str) -> DsCommand | None:
    return next(
        (
            c
            for c in o.commands
            if c.action == "switch_sign"
            and c.segment_code == seg_code
            and c.status == "pending"
            and c.phase == o.phase
        ),
        None,
    )


def clear_is_valid(o: DsOrder, s: DsSegment) -> bool:
    return (
        s.clear_status == "confirmed"
        and s.clear_phase == o.phase
        and s.occupancy_state == "empty_detected"
    )


def fence_phase(db: Session, o: DsOrder, *, reason: str, actor: str = "系统") -> None:
    """推进阶段栅栏：旧阶段指令/回执失效，未确认设备瞬态回落到最近确认状态。

    不删除任何历史：指令仍保留（便于晚到回执关联并判 stale_phase），
    车辆台账与日志原样保留，实际通行不可抹除。
    """
    o.phase += 1
    o.connection_rechecked = False
    o.connection_recheck_at_min = None
    for d in o.devices:
        if d.pending:
            d.pending = False
            d.state = d.confirmed_state
    add_log(db, o, f"阶段栅栏推进至第 {o.phase} 阶段：{reason}",
            level="warn", event="phase_fence", actor=actor)


# ---------------------------------------------------------------- 种子 / 重置


def seed_direction_switch(db: Session, *, reset: bool = False) -> DsOrder:
    existing = db.scalar(select(DsOrder).where(DsOrder.code == ORDER_CODE))
    if existing is not None and not reset:
        return existing

    if reset:
        for model in (
            DsReceipt,
            DsLog,
            DsCommand,
            DsVehicleEvent,
            DsDevice,
            DsSegment,
            DsOrder,
        ):
            db.execute(delete(model))
        db.commit()

    o = DsOrder(
        code=ORDER_CODE,
        title="借用车道反向通行办理（A/B 可隔离段·全虚构）",
        permit_code="YG-2026-001",
        status="draft",
        strategy=None,
        original_direction=WEST,
        requested_direction=EAST,
        version=1,
        phase=1,
        clock_min=0,
    )
    db.add(o)
    db.flush()

    for spec in SEGMENT_SPEC:
        db.add(
            DsSegment(
                order_id=o.id,
                code=spec["code"],
                name=spec["name"],
                position=spec["position"],
                chainage_start_m=spec["start"],
                chainage_end_m=spec["end"],
                field_direction=WEST,
                feed_state="online",
                occupancy_state="occupied" if spec["code"] == "A" else "empty_detected",
                inside_count=2 if spec["code"] == "A" else 0,
                ledger_balance=2 if spec["code"] == "A" else 0,
                entry_count=2,
                exit_count=0 if spec["code"] == "A" else 1,
                seq_max=2,
                integrity="ok",
                basis="ledger",
            )
        )

    for code, name, kind, scope, state, confirmed in DEVICE_SPEC:
        db.add(
            DsDevice(
                order_id=o.id,
                code=code,
                name=name,
                kind=kind,
                scope=scope,
                state=state,
                confirmed_state=confirmed,
                pending=False,
                sim_mode="auto_success",
            )
        )

    db.flush()

    # 初始车辆台账：A 两车（计划第 3、5 分钟原方向驶离）；B 一进一出已平衡为空
    db.add_all(
        [
            DsVehicleEvent(
                order_id=o.id, segment_code="A", seq=1, phase=1, kind="entry",
                at_min=0, vehicle_ref="云A·1001", planned_exit_min=3,
                disposition="applied", source="seed", note="场景开始时已在 A 段",
            ),
            DsVehicleEvent(
                order_id=o.id, segment_code="A", seq=2, phase=1, kind="entry",
                at_min=0, vehicle_ref="云A·1002", planned_exit_min=5,
                disposition="applied", source="seed", note="场景开始时已在 A 段",
            ),
            DsVehicleEvent(
                order_id=o.id, segment_code="B", seq=1, phase=1, kind="entry",
                at_min=0, vehicle_ref="云B·2001", disposition="applied",
                source="seed", note="开场前进入 B 段",
            ),
            DsVehicleEvent(
                order_id=o.id, segment_code="B", seq=2, phase=1, kind="exit",
                at_min=0, vehicle_ref="云B·2001", disposition="applied",
                source="seed", note="开场前已原方向驶离，B 已空",
            ),
        ]
    )

    add_log(
        db, o,
        "虚构场景就绪：A 段 2 车（约第 5 分钟全部驶离），B 段已空，"
        "段间门已确认关闭，两端入口开启，A/B 标志均为原方向(西向)。请求反向为东向。",
        level="info", event="seed",
    )
    db.commit()

    o = db.scalar(select(DsOrder).where(DsOrder.code == ORDER_CODE))
    recompute_all(db, o)
    db.commit()
    return o


# ---------------------------------------------------------------- 占用推导


def _applied_events(db: Session, o: DsOrder, seg_code: str) -> list[DsVehicleEvent]:
    return list(
        db.scalars(
            select(DsVehicleEvent)
            .where(
                DsVehicleEvent.order_id == o.id,
                DsVehicleEvent.segment_code == seg_code,
                DsVehicleEvent.disposition == "applied",
            )
            .order_by(DsVehicleEvent.id.asc())
        ).all()
    )


def recompute_segment(db: Session, o: DsOrder, s: DsSegment) -> list[str]:
    """重算单段占用与完整性；若已确认清空被新事实推翻，则撤销确认并栅栏。

    返回本次新产生的 overturn 原因列表（通常 0 或 1 条）。
    """
    events = _applied_events(db, o, s.code)
    entries = sum(1 for e in events if e.kind == "entry")
    exits = sum(1 for e in events if e.kind == "exit")
    balance = entries - exits
    seqs = [e.seq for e in events if e.seq is not None]
    seq_max = max(seqs) if seqs else 0

    s.entry_count = entries
    s.exit_count = exits
    s.ledger_balance = balance
    s.seq_max = seq_max

    # 传感器 / 台账完整性
    if s.feed_state == "offline":
        integrity = "offline"
    elif s.count_flag:
        integrity = "imbalance"
    elif seqs:
        have = set(seqs)
        full = set(range(1, seq_max + 1))
        integrity = "ok" if have == full and len(seqs) == len(have) else "gap"
    else:
        integrity = "ok"
    s.integrity = integrity

    # 占用结论：人工复核基准优先（显式人工动作，非超时归零）
    if s.manual_valid and s.manual_base_count is not None:
        base_id = s.manual_base_event_id or 0
        delta = 0
        for e in events:
            if e.id > base_id:
                delta += 1 if e.kind == "entry" else -1
        count = s.manual_base_count + delta
        s.inside_count = count
        s.occupancy_state = "empty_detected" if count <= 0 else "occupied"
        if count < 0:
            # 台账比人工清点多出驶离：说明基准之后又有车离开，钳到 0 但保留不平提示
            s.inside_count = 0
            s.occupancy_state = "empty_detected"
    elif integrity != "ok":
        # 缺号 / 不平 / 断联：保持未知，绝不自动归零
        s.inside_count = None
        s.occupancy_state = "unknown"
    else:
        s.inside_count = balance
        s.occupancy_state = "empty_detected" if balance == 0 else "occupied"

    # 清空确认被推翻：当前阶段的确认 + 现在不再满足“空且入口实际关闭”
    overturned: list[str] = []
    if s.clear_status == "confirmed" and s.clear_phase == o.phase:
        reasons: list[str] = []
        if s.occupancy_state == "unknown":
            reasons.append(
                f"占用状态变为未知（{INTEGRITY_LABELS.get(s.integrity, s.integrity)}）"
            )
        elif s.occupancy_state != "empty_detected":
            reasons.append(f"台账显示仍有 {s.inside_count} 辆车")
        ent = entrance_for(o, s.code)
        if ent.confirmed_state != "closed":
            reasons.append(f"{ent.name}已不再是实际关闭状态")
        if reasons:
            reason = "；".join(reasons)
            s.clear_status = "overturned"
            s.overturn_reason = reason
            s.overturned_at_min = o.clock_min
            overturned.append(reason)
            fence_phase(
                db, o,
                reason=f"{s.code} 段清空确认被推翻：{reason}",
            )
            add_log(
                db, o,
                f"⚠ {s.code} 段清空确认被推翻：{reason}。"
                "B 段已反向的局部服务保持隔离不受影响；与该段相关的旧阶段回执将被隔离。",
                level="danger", event="clear_overturned",
            )
    return overturned


def recompute_all(db: Session, o: DsOrder) -> None:
    for s in o.segments:
        recompute_segment(db, o, s)


# ---------------------------------------------------------------- 策略 / 方向命令


def choose_strategy(
    db: Session, oid: int, user: User, strategy: str, expected_version: int | None
) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    if strategy not in ("whole", "segmented"):
        conflict("strategy 必须是 whole（整条）或 segmented（分段）", code="bad_strategy")
    require_live(o)
    if o.strategy is not None and o.strategy != strategy and o.status != "draft":
        # 允许在段间门失败等场景从 segmented 改为 whole 兜底；记录变更
        add_log(db, o, f"边界方案由 {o.strategy} 改为 {strategy}",
                level="warn", event="strategy_change", actor=user.display_name)
    o.strategy = strategy
    if o.status == "draft":
        o.status = "active"
    add_log(
        db, o,
        "选择" + ("整条统一切换方案：阶段少，但空的 B 段支路也须等到第 6 分钟"
                  if strategy == "whole"
                  else "分段切换方案：凭已确认关闭的段间门先反 B、第 1 分钟开放 B 支路，"
                       "A 清空反向后第 6 分钟核对联通；相邻反向段严禁经门相通"),
        level="success", event="choose_strategy", actor=user.display_name,
    )
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def request_direction(
    db: Session,
    oid: int,
    user: User,
    target: str,
    expected_version: int | None,
) -> DsOrder:
    """两人同时下发相反方向命令的碰撞入口：版本 + 行锁决定唯一胜者。"""
    o = lock_order(db, oid, expected_version)
    if target not in (EAST, WEST):
        conflict("target_direction 必须是 east 或 west", code="bad_direction")
    require_live(o)
    before = o.requested_direction
    o.requested_direction = target
    add_log(
        db, o,
        f"方向命令：请求方向 {DIRECTION_SHORT.get(before, before)} → "
        f"{DIRECTION_SHORT.get(target, target)}（操作人 {user.display_name}，基于 v{expected_version}）",
        level="info" if target == before else "warn",
        event="request_direction", actor=user.display_name,
    )
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 指令 / 回执


def _issue_command(
    db: Session,
    o: DsOrder,
    *,
    device_code: str,
    action: str,
    segment_code: str | None = None,
    payload: str = "",
    ready_at_min: int | None = None,
) -> DsCommand:
    cmd = DsCommand(
        order_id=o.id,
        command_no=f"DSC-{uuid.uuid4().hex[:12].upper()}",
        phase=o.phase,
        device_code=device_code,
        segment_code=segment_code,
        action=action,
        payload=payload,
        status="pending",
        ready_at_min=ready_at_min,
    )
    db.add(cmd)
    db.flush()
    return cmd


def _apply_command_result(
    db: Session,
    o: DsOrder,
    cmd: DsCommand,
    result: str,
    *,
    source: str = "simulator",
    note: str = "",
    receipt_no: str | None = None,
) -> tuple[DsReceipt, str]:
    """唯一的回执应用入口，执行阶段栅栏。返回 (receipt, disposition)。"""
    if receipt_no:
        existed = db.scalar(select(DsReceipt).where(DsReceipt.receipt_no == receipt_no))
        if existed is not None:
            return existed, "duplicate"
    else:
        receipt_no = f"DSR-{uuid.uuid4().hex[:16].upper()}"

    stale = cmd.phase != o.phase
    rcpt = DsReceipt(
        receipt_no=receipt_no,
        order_id=o.id,
        command_id=cmd.id,
        phase=cmd.phase,
        device_code=cmd.device_code,
        segment_code=cmd.segment_code,
        action=cmd.action,
        result=result,
        source=source,
        disposition="stale_phase" if stale else "applied",
        note=note,
    )
    db.add(rcpt)

    cmd.status = "responded"
    cmd.result = result
    cmd.responded_at = datetime.now()

    d = dev(o, cmd.device_code) if cmd.device_code else None

    if stale:
        rcpt.note = (note + " | " if note else "") + (
            f"回执属于第 {cmd.phase} 阶段，当前为第 {o.phase} 阶段；"
            "已留痕隔离，不改变当前门/入口/标志与互锁"
        )
        add_log(
            db, o,
            f"⌛ 旧阶段（第 {cmd.phase} 阶段）{cmd.device_code} {cmd.action} "
            f"{'成功' if result == 'confirmed' else '失败'}回执晚到，已标记 stale_phase，"
            "未越过当前互锁。",
            level="warn", event="stale_receipt",
        )
        db.flush()
        return rcpt, "stale_phase"

    # 当前阶段：真正应用设备状态
    if d is not None:
        d.pending = False
        d.last_result = result
        d.last_note = note

    if result != "confirmed":
        if d is not None:
            d.state = "fault"
        add_log(db, o, f"✗ {cmd.device_code} {cmd.action} 被拒绝/失败：{note or '模拟设备退回'}",
                level="danger", event="device_rejected")
        db.flush()
        return rcpt, "applied"

    # confirmed
    if cmd.action == "switch_sign" and cmd.segment_code:
        s = seg(o, cmd.segment_code)
        target = cmd.payload or o.requested_direction
        s.field_direction = target
        if d is not None:
            d.state = target
            d.confirmed_state = target
        add_log(
            db, o,
            f"✔ {s.code} 段方向标志已确认切换为 {DIRECTION_LABELS.get(target, target)}"
            f"（用时 {SIGN_CONFIRM_MIN} 模拟分钟），现场已确认方向更新。",
            level="success", event="sign_confirmed",
        )
    elif cmd.action in ("close", "open") and d is not None:
        target_state = "closed" if cmd.action == "close" else "open"
        d.state = target_state
        d.confirmed_state = target_state
        label = {"ENT_A": "西端入口", "ENT_B": "东端入口",
                 "GATE_AB": "段间门", "BR_B": "B 支路门"}.get(d.code, d.name)
        add_log(db, o, f"✔ {label}实际{ '关闭' if target_state == 'closed' else '开放'}已确认。",
                level="success", event="boundary_confirmed")
        if d.code == "BR_B" and target_state == "open" and o.branch_service_at_min is None:
            o.branch_service_at_min = o.clock_min
            add_log(db, o,
                    f"🟢 第 {o.clock_min} 分钟：B 段已反向且隔离，独立支路恢复局部服务"
                    "（A 段仍在原方向清空，段间门保持关闭）。",
                    level="success", event="branch_service")
        if d.code == "GATE_AB" and target_state == "open" and o.full_connected_at_min is None:
            o.full_connected_at_min = o.clock_min
            add_log(db, o,
                    f"🟢 第 {o.clock_min} 分钟：两边方向已重新核对一致，段间隔离门开启，"
                    "全线具备联通条件。",
                    level="success", event="full_connected")

    _maybe_complete(db, o)
    db.flush()
    return rcpt, "applied"


def _maybe_complete(db: Session, o: DsOrder) -> bool:
    if o.status not in ("active", "rolling_back") or not o.strategy:
        return False
    ents_closed_open = all(dev(o, c).confirmed_state == "open" for c in ("ENT_A", "ENT_B"))
    dirs_target = all(seg(o, c).field_direction == o.requested_direction for c in ("A", "B"))
    if not (ents_closed_open and dirs_target):
        return False
    if o.strategy == "segmented" and dev(o, "GATE_AB").confirmed_state != "open":
        return False
    o.status = "completed"
    o.completed_at_min = o.clock_min
    add_log(
        db, o,
        f"🏁 第 {o.clock_min} 分钟：两端入口按新方向重新开放，现场标志方向与请求一致"
        + ("，段间门已联通" if o.strategy == "segmented" else "")
        + "，方向切换办理完成。历史通行记录完整保留。",
        level="success", event="completed",
    )
    return True


# ---------------------------------------------------------------- 边界动作门禁


def direction_condition_missing(o: DsOrder, s: DsSegment) -> list[dict]:
    """某段切换方向前尚未满足的强制条件（空列表=允许下发标志切换）。"""
    missing: list[dict] = []
    ent = entrance_for(o, s.code)
    if ent.confirmed_state != "closed":
        missing.append({"code": "entrance_not_closed",
                        "label": f"{ent.name}尚未实际关闭确认"})
    # 段间门只有“分段方案”才是隔离边界；整条方案以两端入口为边界，
    # 两段同时反向，内部门处于开或关都不会形成相邻反向段。
    if o.strategy == "segmented":
        gate = dev(o, "GATE_AB")
        if gate.confirmed_state != "closed":
            missing.append({"code": "gate_not_closed",
                            "label": "段间隔离门尚未实际关闭确认，隔离边界未落实"})
    # B 独立支路在 B 反向之前必须封闭（两种方案都一样）
    if s.code == "B":
        br = dev(o, "BR_B")
        if br.confirmed_state != "closed":
            missing.append({"code": "branch_not_closed",
                            "label": "B 段独立支路门未关闭，隔离边界未落实"})
    if s.occupancy_state == "unknown":
        missing.append({"code": "occupancy_unknown",
                        "label": f"{s.code} 段占用未知（{INTEGRITY_LABELS.get(s.integrity)}），禁止判空"})
    elif s.occupancy_state != "empty_detected" or not clear_is_valid(o, s):
        if s.clear_status == "overturned":
            missing.append({"code": "clear_overturned",
                            "label": f"{s.code} 段清空确认已被推翻，须继续清空/复核后重新确认"})
        else:
            missing.append({"code": "clear_not_confirmed",
                            "label": f"{s.code} 段尚未完成有效的清空确认"})
    return missing


def _gate_open_requirements(o: DsOrder) -> None:
    a, b = seg(o, "A"), seg(o, "B")
    if a.field_direction != b.field_direction:
        conflict(
            "A/B 两段现场已确认方向相反，禁止开启段间门让相反方向相邻段经隔离门相通；"
            "须先完成未反向段的清空与标志切换",
            code="opposite_directions_gate_blocked",
            directions={"A": a.field_direction, "B": b.field_direction},
        )
    if not o.connection_rechecked:
        conflict("开启段间门前必须先执行“联通前重新核对两边方向”",
                 code="recheck_required")
    if a.field_direction != o.requested_direction:
        conflict("两边方向虽一致，但与本次请求/回切目标方向不符",
                 code="direction_mismatch")


def _branch_open_requirements(o: DsOrder) -> None:
    if o.strategy != "segmented":
        conflict("整条统一切换方案下，空的 B 段支路也必须等待全线在第 6 分钟统一恢复，"
                 "不能提前开放支路", code="whole_branch_waits")
    b = seg(o, "B")
    if b.field_direction != o.requested_direction:
        conflict("B 段方向标志尚未确认切换到请求方向，不能开放 B 独立支路",
                 code="b_not_reversed")
    gate = dev(o, "GATE_AB")
    if gate.confirmed_state != "closed":
        conflict("段间门未保持关闭，B 与仍在原方向的 A 相通，不能开放 B 支路",
                 code="gate_not_isolated")


def _entrance_open_requirements(o: DsOrder) -> None:
    for code in ("A", "B"):
        if seg(o, code).field_direction != o.requested_direction:
            conflict(
                f"{code} 段现场标志尚未确认到目标方向，提前开放端入口会放入错误方向车辆",
                code="sign_not_switched",
            )


def act_boundary(
    db: Session,
    oid: int,
    user: User,
    device_code: str,
    action: str,
    expected_version: int | None = None,
) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if not o.strategy:
        conflict("请先选择整条或分段边界方案", code="strategy_required")
    d = db.scalar(select(DsDevice).where(
        DsDevice.order_id == o.id, DsDevice.code == device_code))
    if d is None:
        raise HTTPException(404, "设备不存在")
    if d.kind == "sign":
        conflict("方向标志请使用切换标志动作", code="use_sign_endpoint")
    if action not in ("close", "open"):
        raise HTTPException(422, "action 必须是 close/open")

    if action == "open":
        if device_code in ("ENT_A", "ENT_B"):
            _entrance_open_requirements(o)
        elif device_code == "GATE_AB":
            _gate_open_requirements(o)
        elif device_code == "BR_B":
            _branch_open_requirements(o)

    cmd = _issue_command(db, o, device_code=device_code, action=action,
                         segment_code=d.scope if d.scope in ("A", "B") else None)
    d.pending = True
    d.state = "closing" if action == "close" else "opening"

    actor = user.display_name
    if d.sim_mode == "manual":
        add_log(db, o, f"已下发 {d.name} {action} 指令，等待现场/模拟器回执。",
                event="command_issued", actor=actor)
    else:
        result = "confirmed" if d.sim_mode == "auto_success" else "rejected"
        _apply_command_result(
            db, o, cmd, result, source="simulator-auto",
            note=("模拟器自动成功" if result == "confirmed" else "模拟器配置为自动拒绝/关闭失败"),
        )
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def close_all_entrances(db: Session, oid: int, user: User,
                        expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if not o.strategy:
        conflict("请先选择整条或分段边界方案", code="strategy_required")
    actor = user.display_name
    for code in ("ENT_A", "ENT_B"):
        d = dev(o, code)
        if d.confirmed_state == "closed" and not d.pending:
            continue
        cmd = _issue_command(db, o, device_code=code, action="close", segment_code=code[-1])
        d.pending = True
        d.state = "closing"
        if d.sim_mode == "manual":
            add_log(db, o, f"已下发 {d.name} 关闭指令，等待回执。", actor=actor)
        else:
            result = "confirmed" if d.sim_mode == "auto_success" else "rejected"
            _apply_command_result(db, o, cmd, result, source="simulator-auto",
                                  note="一键入口禁行：模拟器回执")
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def reopen_entrances(db: Session, oid: int, user: User,
                     expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if not o.strategy:
        conflict("尚未选择边界方案", code="strategy_required")
    _entrance_open_requirements(o)
    for code in ("ENT_A", "ENT_B"):
        d = dev(o, code)
        if d.confirmed_state == "open":
            continue
        cmd = _issue_command(db, o, device_code=code, action="open", segment_code=code[-1])
        d.pending = True
        d.state = "opening"
        if d.sim_mode == "manual":
            continue
        result = "confirmed" if d.sim_mode == "auto_success" else "rejected"
        _apply_command_result(db, o, cmd, result, source="simulator-auto",
                              note="重新开放：模拟器回执")
    _maybe_complete(db, o)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def manual_confirm_boundary(
    db: Session, oid: int, user: User, device_code: str, state: str,
    note: str, expected_version: int | None,
) -> DsOrder:
    """人工现场处置 / 复核后，直接确认某边界设备的实际开/关状态。"""
    o = lock_order(db, oid, expected_version)
    require_live(o)
    d = db.scalar(select(DsDevice).where(
        DsDevice.order_id == o.id, DsDevice.code == device_code))
    if d is None or d.kind == "sign":
        raise HTTPException(404, "边界设备不存在")
    if state not in ("open", "closed"):
        raise HTTPException(422, "state 必须是 open/closed")
    cmd = _issue_command(db, o, device_code=device_code, action="manual_confirm",
                         segment_code=d.scope if d.scope in ("A", "B") else None)
    _apply_command_result(
        db, o, cmd, "confirmed", source="field-manual",
        note=f"人工现场复核确认：实际为{ '关闭' if state == 'closed' else '开放'}。{note}",
    )
    # manual_confirm 的 apply 不会据此改 target_state，这里按人工结论落状态
    d.state = state
    d.confirmed_state = state
    d.pending = False
    add_log(db, o, f"🧑‍🔧 {d.name} 经人工复核确认为「{state}」：{note}",
            level="warn", event="manual_boundary", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 清空 / 复核


def confirm_clear(
    db: Session, oid: int, user: User, seg_code: str, note: str,
    expected_version: int | None,
) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if not o.strategy:
        conflict("请先选择边界方案", code="strategy_required")
    if seg_code not in ("A", "B"):
        raise HTTPException(422, "segment 必须是 A/B")
    s = seg(o, seg_code)
    recompute_segment(db, o, s)
    ent = entrance_for(o, seg_code)
    if ent.confirmed_state != "closed":
        conflict(f"{ent.name}尚未实际关闭，不能核实 {seg_code} 段清空",
                  code="entrance_not_closed")
    if s.occupancy_state == "unknown":
        conflict(
            f"{seg_code} 段因{INTEGRITY_LABELS.get(s.integrity, s.integrity)}处于未知，"
            "不能确认清空；请补传事件/继续清空或人工复核清点",
            code="occupancy_unknown",
            integrity=s.integrity,
        )
    if s.occupancy_state != "empty_detected":
        conflict(f"{seg_code} 段仍有 {s.inside_count} 辆车，不能确认清空",
                 code="not_empty", inside_count=s.inside_count)

    s.clear_status = "confirmed"
    s.clear_phase = o.phase
    s.clear_confirmed_by = user.id
    s.clear_confirmed_at_min = o.clock_min
    basis = (
        f"占用依据：{ '人工复核清点' if s.basis == 'manual' else '车辆事件台账'}"
        f"；进入 {s.entry_count} / 驶离 {s.exit_count} / 结存 {s.inside_count}"
        f"；序号至 #{s.seq_max}，完整性={INTEGRITY_LABELS.get(s.integrity, s.integrity)}"
    )
    s.clear_basis = basis + (f"；备注：{note}" if note else "")
    s.overturn_reason = ""
    add_log(db, o, f"✅ 第 {o.clock_min} 分钟：{seg_code} 段清空确认完成（第 {o.phase} 阶段）。{basis}",
            level="success", event="clear_confirmed", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def manual_reconcile(
    db: Session, oid: int, user: User, seg_code: str, actual_count: int,
    note: str, expected_version: int | None,
) -> DsOrder:
    """人工复核清点：为 unknown 段建立显式人工基准（可 0 辆），不是超时归零。"""
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if seg_code not in ("A", "B") or actual_count < 0:
        raise HTTPException(422, "segment=A/B 且 actual_count 为非负整数")
    s = seg(o, seg_code)
    last_id = db.scalar(
        select(DsVehicleEvent.id)
        .where(DsVehicleEvent.order_id == o.id,
               DsVehicleEvent.segment_code == seg_code,
               DsVehicleEvent.disposition == "applied")
        .order_by(DsVehicleEvent.id.desc()).limit(1)
    )
    s.basis = "manual"
    s.manual_valid = True
    s.manual_base_count = actual_count
    s.manual_base_event_id = last_id or 0
    s.manual_by = user.id
    s.manual_at_min = o.clock_min
    s.manual_note = note or "现场人工清点复核"
    # 人工清点同时清除“计数不平”标志；断联徽标保留但以人工基准为准
    s.count_flag = False
    recompute_segment(db, o, s)
    add_log(
        db, o,
        f"🧑‍🔧 {seg_code} 段人工复核清点：实际 {actual_count} 辆，以此为占用基准"
        f"（后续事件在此基准上增减）。{note}",
        level="warn", event="manual_reconcile", actor=user.display_name,
    )
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 标志切换


def switch_segment_sign(
    db: Session, oid: int, user: User, seg_code: str, expected_version: int | None
) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if not o.strategy:
        conflict("请先选择边界方案", code="strategy_required")
    if seg_code not in ("A", "B"):
        raise HTTPException(422, "segment 必须是 A/B")
    s = seg(o, seg_code)
    recompute_segment(db, o, s)
    if s.field_direction == o.requested_direction:
        conflict(f"{seg_code} 段标志已是目标方向", code="already_switched")
    if sign_pending_command(o, seg_code):
        conflict(f"{seg_code} 段标志切换正在等待 1 分钟确认", code="sign_pending")
    missing = direction_condition_missing(o, s)
    if missing:
        raise HTTPException(409, detail={
            "message": f"{seg_code} 段尚未满足改变方向的全部互锁条件",
            "code": "interlock_not_satisfied", "missing": missing,
        })
    cmd = _issue_command(
        db, o, device_code=f"SIGN_{seg_code}", segment_code=seg_code,
        action="switch_sign", payload=o.requested_direction,
        ready_at_min=o.clock_min + SIGN_CONFIRM_MIN,
    )
    sd = dev(o, f"SIGN_{seg_code}")
    sd.state = "switching"
    sd.pending = True
    add_log(db, o,
            f"🚦 {seg_code} 段方向标志开始切换为 {DIRECTION_SHORT[o.requested_direction]}，"
            f"须满 {SIGN_CONFIRM_MIN} 模拟分钟并收到确认（最早第 {cmd.ready_at_min} 分钟）。",
            event="sign_issued", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def switch_whole_sign(db: Session, oid: int, user: User,
                      expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    if o.strategy != "whole":
        conflict("整条标志统一切换仅在 whole 方案下可用；分段方案请逐段切换",
                 code="not_whole")
    all_missing: dict[str, list] = {}
    for code in ("A", "B"):
        s = seg(o, code)
        recompute_segment(db, o, s)
        if s.field_direction == o.requested_direction:
            continue
        if sign_pending_command(o, code):
            all_missing[code] = [{"code": "sign_pending", "label": "该段标志切换确认中"}]
            continue
        m = direction_condition_missing(o, s)
        if m:
            all_missing[code] = m
    if all_missing:
        raise HTTPException(409, detail={
            "message": "整条统一切换要求 A/B 两段都入口关闭、核实为空且隔离边界落实",
            "code": "interlock_not_satisfied", "missing_by_segment": all_missing,
        })
    actor = user.display_name
    for code in ("A", "B"):
        s = seg(o, code)
        if s.field_direction == o.requested_direction:
            continue
        cmd = _issue_command(
            db, o, device_code=f"SIGN_{code}", segment_code=code,
            action="switch_sign", payload=o.requested_direction,
            ready_at_min=o.clock_min + SIGN_CONFIRM_MIN,
        )
        sd = dev(o, f"SIGN_{code}")
        sd.state = "switching"
        sd.pending = True
    add_log(db, o,
            f"🚦 整条 A+B 标志统一切换开始，须 {SIGN_CONFIRM_MIN} 分钟获得确认"
            f"（最早第 {o.clock_min + 1} 分钟）。",
            level="info", event="whole_sign_issued", actor=actor)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 联通核对


def recheck_connection(db: Session, oid: int, user: User,
                       expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    require_live(o)
    a, b = seg(o, "A"), seg(o, "B")
    if a.field_direction != b.field_direction:
        conflict("联通核对未通过：A/B 现场已确认方向相反，不能开隔离门",
                 code="directions_opposite",
                 directions={"A": a.field_direction, "B": b.field_direction})
    if a.field_direction != o.requested_direction:
        conflict("联通核对未通过：两边方向与本次目标方向不一致",
                 code="direction_mismatch")
    o.connection_rechecked = True
    o.connection_recheck_at_min = o.clock_min
    add_log(db, o,
            f"🔍 第 {o.clock_min} 分钟联通前复核：A、B 标志均为"
            f"{DIRECTION_SHORT[a.field_direction]}，方向一致，同意随后开启段间门。",
            level="success", event="recheck", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 取消 / 回切 / 人工终结


def cancel_order(db: Session, oid: int, user: User, reason: str,
                 expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    if o.status in ("completed", "closed_manual"):
        conflict("已终结的办理单不能取消；如需反向请新建/发起回切办理", code="terminal")
    if o.status == "canceled_hold":
        conflict("该办理单已处于取消保持状态", code="already_canceled")
    o.status = "canceled_hold"
    o.canceled_at_min = o.clock_min
    o.cancel_reason = reason or "操作员取消"
    fence_phase(db, o, reason="操作员取消办理，所有在途指令与晚到回执按旧阶段隔离",
                actor=user.display_name)
    add_log(db, o,
            "🛑 操作员取消本次方向切换办理。注意：现场标志/门/入口的已确认实际状态保持不变，"
            "不会把方向字段回滚；车辆历史通行记录不删除。下一步可“安全回切办理”"
            "（重新走完整互锁恢复原方向）或“人工复核终结”。",
            level="danger", event="cancel", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def begin_rollback(db: Session, oid: int, user: User,
                   expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    if o.status != "canceled_hold":
        conflict("只有“已取消·现场保持”的办理单才能发起安全回切办理",
                 code="not_canceled")
    # 安全回切：以现场实际已确认方向为准，目标设为其反方向（通常即原方向 west）
    confirmed = [seg(o, c).field_direction for c in ("A", "B")]
    if confirmed[0] == confirmed[1]:
        target = OPPOSITE[confirmed[0]]
    else:
        # 分段中途取消、两段方向不一致：回切目标统一为初始原方向，逐段重走互锁
        target = o.original_direction
    o.status = "rolling_back"
    o.strategy = "whole"  # 回切默认最稳妥的整条统一方案
    o.requested_direction = target
    fence_phase(db, o, reason=f"发起安全回切，目标 {DIRECTION_SHORT[target]}，旧确认全部需重做",
                actor=user.display_name)
    add_log(db, o,
            f"↩ 开始安全回切办理：目标 {DIRECTION_LABELS[target]}。"
            "这不是字段回滚：仍须关闭入口、重新核实各段为空、落实隔离并重新切换标志。",
            level="warn", event="rollback_start", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def manual_close_order(db: Session, oid: int, user: User, note: str,
                       expected_version: int | None) -> DsOrder:
    o = lock_order(db, oid, expected_version)
    if o.status in ("completed", "closed_manual"):
        conflict("办理单已终结", code="terminal")
    o.status = "closed_manual"
    o.manual_closed_at_min = o.clock_min
    o.manual_by = user.id
    o.manual_note = note or "人工复核后终结，现场按人工调度指令处置"
    fence_phase(db, o, reason="转人工复核终结，在途自动指令全部作废",
                actor=user.display_name)
    add_log(db, o, f"🧑‍⚖️ 办理转人工复核并终结：{o.manual_note}。历史台账与日志保留。",
            level="warn", event="manual_close", actor=user.display_name)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


# ---------------------------------------------------------------- 指令回执（含晚到）


def respond_command(
    db: Session, command_id: int, user: User | None, result: str,
    note: str = "", receipt_no: str | None = None, source: str = "simulator-manual",
) -> tuple[DsReceipt, str]:
    cmd = db.get(DsCommand, command_id)
    if cmd is None:
        raise HTTPException(404, "指令不存在")
    o = get_order(db, cmd.order_id)

    # 当前阶段的标志成功回执必须满足 1 分钟确认时长
    if (result == "confirmed" and cmd.action == "switch_sign"
            and cmd.phase == o.phase and cmd.ready_at_min is not None
            and o.clock_min < cmd.ready_at_min):
        conflict(
            f"方向标志切换需 {SIGN_CONFIRM_MIN} 分钟获得确认，"
            f"最早第 {cmd.ready_at_min} 模拟分钟（当前第 {o.clock_min} 分钟）",
            code="sign_confirm_too_early",
            ready_at_min=cmd.ready_at_min,
        )

    actor = user.display_name if user else "模拟器"
    rcpt, disp = _apply_command_result(
        db, o, cmd, result, source=source,
        note=note or ("人工触发回执" if user else "模拟器回执"),
        receipt_no=receipt_no,
    )
    if disp == "applied":
        o.version += 1
    db.commit()
    db.refresh(rcpt)
    return rcpt, disp


# ---------------------------------------------------------------- 模拟器：时钟 / 车辆 / 异常


def advance_clock(db: Session, oid: int, minutes: int) -> tuple[DsOrder, dict]:
    o = lock_order(db, oid, None)
    if o.status not in ("active", "rolling_back", "draft"):
        conflict("当前办理状态不能推进模拟时钟", code="bad_status")
    minutes = max(1, min(minutes or 1, 120))
    o.clock_min += minutes
    new_clock = o.clock_min

    exited: list[dict] = []
    # 1) 计划中的初始车辆按原方向驶离
    for ev in list(db.scalars(
        select(DsVehicleEvent).where(
            DsVehicleEvent.order_id == o.id,
            DsVehicleEvent.disposition == "applied",
            DsVehicleEvent.kind == "entry",
            DsVehicleEvent.planned_exit_min.is_not(None),
        )
    ).all()):
        if ev.planned_exit_min is None or ev.planned_exit_min > new_clock:
            continue
        already = db.scalar(
            select(DsVehicleEvent.id).where(
                DsVehicleEvent.order_id == o.id,
                DsVehicleEvent.vehicle_ref == ev.vehicle_ref,
                DsVehicleEvent.kind == "exit",
                DsVehicleEvent.disposition == "applied",
            ).limit(1)
        )
        if already:
            continue
        exit_ev = DsVehicleEvent(
            order_id=o.id, segment_code=ev.segment_code,
            seq=_next_seq(db, o, ev.segment_code), phase=o.phase,
            kind="exit", at_min=ev.planned_exit_min,
            vehicle_ref=ev.vehicle_ref, disposition="applied",
            source="simulator", note=f"模拟：{ev.vehicle_ref} 按原方向驶离",
        )
        db.add(exit_ev)
        db.flush()  # autoflush=False：立即落库，保证同段下一辆取到连续序号
        exited.append({"segment": ev.segment_code, "vehicle_ref": ev.vehicle_ref,
                       "at_min": ev.planned_exit_min})

    recompute_all(db, o)

    # 2) 到时的当前阶段标志指令自动确认（manual 模式除外）
    confirmed_signs: list[str] = []
    for cmd in list(db.scalars(
        select(DsCommand).where(DsCommand.order_id == o.id,
                                DsCommand.action == "switch_sign",
                                DsCommand.status == "pending")
    ).all()):
        if cmd.phase != o.phase:
            continue
        if cmd.ready_at_min is None or cmd.ready_at_min > new_clock:
            continue
        sd = dev(o, cmd.device_code)
        if sd.sim_mode == "manual":
            continue
        result = "confirmed" if sd.sim_mode == "auto_success" else "rejected"
        _, disp = _apply_command_result(
            db, o, cmd, result, source="simulator-auto",
            note=f"满 {SIGN_CONFIRM_MIN} 分钟，模拟器" + ("确认标志到位" if result == "confirmed" else "回报切换失败"),
        )
        if disp == "applied" and result == "confirmed":
            confirmed_signs.append(cmd.segment_code or "")

    o.version += 1
    db.commit()
    db.refresh(o)
    return o, {"clock_min": new_clock, "exited": exited, "confirmed_signs": confirmed_signs}


def _next_seq(db: Session, o: DsOrder, seg_code: str) -> int:
    mx = db.scalar(
        select(DsVehicleEvent.seq)
        .where(DsVehicleEvent.order_id == o.id,
               DsVehicleEvent.segment_code == seg_code,
               DsVehicleEvent.disposition == "applied",
               DsVehicleEvent.seq.is_not(None))
        .order_by(DsVehicleEvent.seq.desc()).limit(1)
    )
    return (mx or 0) + 1


def inject_vehicle_event(
    db: Session, oid: int, body,
) -> tuple[DsVehicleEvent, str]:
    """body: SegmentEventIn。可注入普通事件、缺号、旧阶段晚到事件。"""
    o = lock_order(db, oid, None)
    seg_code = body.segment
    if seg_code not in ("A", "B") or body.kind not in ("entry", "exit"):
        raise HTTPException(422, "segment=A/B, kind=entry/exit")

    # 显式注入到旧阶段：只进该阶段历史，不进入当前占用 / 互锁
    if body.phase is not None and body.phase < o.phase:
        ev = DsVehicleEvent(
            order_id=o.id, segment_code=seg_code,
            seq=body.seq, phase=body.phase, kind=body.kind,
            at_min=body.at_min if body.at_min is not None else o.clock_min,
            vehicle_ref=body.vehicle_ref or f"OLD-{uuid.uuid4().hex[:6]}",
            disposition="stale_phase", source="inject-old-phase",
            note=body.note or f"晚到的第 {body.phase} 阶段入车/事件回执，只更新对应阶段",
        )
        db.add(ev)
        add_log(db, o,
                f"⌛ 收到旧阶段（第 {body.phase} 阶段）{seg_code} 段 {body.kind} "
                "事件，标记 stale_phase，不进入当前占用、不越过互锁。",
                level="warn", event="stale_vehicle")
        o.version += 1
        db.commit()
        db.refresh(ev)
        return ev, "stale_phase"

    # 重复序号幂等提示
    seq = body.seq if body.seq is not None else _next_seq(db, o, seg_code)
    dup = db.scalar(
        select(DsVehicleEvent).where(
            DsVehicleEvent.order_id == o.id,
            DsVehicleEvent.segment_code == seg_code,
            DsVehicleEvent.disposition == "applied",
            DsVehicleEvent.seq == seq,
        )
    )
    if dup is not None:
        conflict(f"{seg_code} 段事件序号 #{seq} 已存在，重复事件被拒绝/幂等忽略",
                 code="duplicate_seq")

    ev = DsVehicleEvent(
        order_id=o.id, segment_code=seg_code, seq=seq, phase=o.phase,
        kind=body.kind,
        at_min=body.at_min if body.at_min is not None else o.clock_min,
        vehicle_ref=body.vehicle_ref or f"V-{uuid.uuid4().hex[:7].upper()}",
        disposition="applied", source=body.source or "simulator",
        note=body.note or ("人工补传事件" if body.seq is not None else "模拟器车辆事件"),
    )
    db.add(ev)
    db.flush()
    recompute_segment(db, o, seg(o, seg_code))
    o.version += 1
    db.commit()
    db.refresh(ev)
    return ev, "applied"


def drain_next(db: Session, oid: int, seg_code: str, count: int = 1) -> dict:
    """继续清空：让指定段内当前未匹配的车按原方向驶离（可执行的恢复动作）。"""
    o = lock_order(db, oid, None)
    if seg_code not in ("A", "B"):
        raise HTTPException(422, "segment=A/B")
    count = max(1, min(count, 20))

    # 找到尚未有 applied exit 匹配的 entry 车辆
    inside_refs: list[str] = []
    for ev in _applied_events(db, o, seg_code):
        if ev.kind == "entry":
            inside_refs.append(ev.vehicle_ref)
        elif ev.kind == "exit" and ev.vehicle_ref in inside_refs:
            inside_refs.remove(ev.vehicle_ref)

    made: list[str] = []
    for ref in inside_refs[:count]:
        db.add(DsVehicleEvent(
            order_id=o.id, segment_code=seg_code,
            seq=_next_seq(db, o, seg_code), phase=o.phase, kind="exit",
            at_min=o.clock_min, vehicle_ref=ref, disposition="applied",
            source="simulator", note=f"继续清空：{ref} 按原方向驶离",
        ))
        db.flush()  # 保证连续 drain 多辆时序号连续
        made.append(ref)
    recompute_segment(db, o, seg(o, seg_code))
    o.version += 1
    db.commit()
    return {"drained": made, "segment": seg_code}


def set_feed_state(db: Session, oid: int, seg_code: str, state: str) -> DsOrder:
    o = lock_order(db, oid, None)
    s = seg(o, seg_code)
    s.feed_state = "offline" if state == "offline" else "online"
    if state == "offline":
        add_log(db, o, f"📡 {seg_code} 段车辆检测器断联：该段立即保持未知，"
                       "推进时间也不会自动归零。", level="danger", event="feed_offline")
    else:
        add_log(db, o, f"📡 {seg_code} 段检测器恢复连接；仍须核对/补传或人工复核后才能判空。",
                level="warn", event="feed_online")
    recompute_segment(db, o, s)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def set_count_flag(db: Session, oid: int, seg_code: str, flag: bool) -> DsOrder:
    o = lock_order(db, oid, None)
    s = seg(o, seg_code)
    s.count_flag = flag
    if flag:
        add_log(db, o, f"⚖ {seg_code} 段注入“计数不平”（轴数/计数与台账不一致），该段保持未知。",
                level="danger", event="imbalance")
    else:
        add_log(db, o, f"⚖ {seg_code} 段计数不平标记已消除，等待核对。", event="imbalance_clear")
    recompute_segment(db, o, s)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def force_device_state(db: Session, oid: int, device_code: str, state: str) -> DsOrder:
    """模拟器直接上报设备实际状态（如段间门实际未关闭/被打开），用于布置失败场景。"""
    o = lock_order(db, oid, None)
    d = db.scalar(select(DsDevice).where(
        DsDevice.order_id == o.id, DsDevice.code == device_code))
    if d is None:
        raise HTTPException(404, "设备不存在")
    d.state = state
    d.confirmed_state = state
    d.pending = False
    add_log(db, o, f"🧪 模拟器强制上报 {d.name} 实际状态={state}（用于异常推演）。",
            level="warn", event="force_device")
    # 门/入口若不再关闭，可能推翻已确认清空（入口条件）——重算触发
    if d.kind == "entrance":
        for s in o.segments:
            recompute_segment(db, o, s)
    o.version += 1
    db.commit()
    db.refresh(o)
    return o


def config_device(db: Session, oid: int, device_code: str, sim_mode: str) -> DsOrder:
    o = lock_order(db, oid, None)
    d = db.scalar(select(DsDevice).where(
        DsDevice.order_id == o.id, DsDevice.code == device_code))
    if d is None:
        raise HTTPException(404, "设备不存在")
    if sim_mode not in ("manual", "auto_success", "auto_reject"):
        raise HTTPException(422, "sim_mode 非法")
    d.sim_mode = sim_mode
    db.commit()
    db.refresh(o)
    return o
