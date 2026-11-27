"""批准后生成控制修订、逐项确认清单与虚构模拟设备。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import ControlItem, Device, Entrance, Permit, Road
from .geometry import chainage_label


def _unit_code(position: int, unit_m: int = 100) -> str:
    return f"U{position // unit_m:02d}"


def build_control_checklist(db: Session, permit: Permit, revision_no: int) -> list[ControlItem]:
    """按修订的实际控制范围生成：警示逐项、隔离逐项、范围内每个入口的告知项。"""
    rev = next(r for r in permit.revisions if r.revision_no == revision_no)
    road = db.get(Road, permit.road_id)
    tag = f"R{revision_no}"
    items: list[ControlItem] = []

    def add_item(
        category: str,
        name: str,
        position: int | None,
        detail: str,
        *,
        entrance: Entrance | None = None,
        device_kind: str = "sign",
    ) -> ControlItem:
        scope_type = "unit" if permit.strategy == "unit100" else "precise"
        unit_code = _unit_code(position) if position is not None and scope_type == "unit" else None
        seq = len([i for i in items if i.category == category]) + 1
        code = f"SIM-{permit.code}-{tag}-{category[:3].upper()}{seq}"
        if entrance is not None:
            code = f"SIM-{permit.code}-{tag}-ENT-{entrance.code}"
        device = Device(
            code=code,
            name=name,
            kind=device_kind,
            road_id=permit.road_id,
            position_m=position,
            entrance_id=entrance.id if entrance else None,
            scope_type=scope_type,
            unit_code=unit_code,
            status="idle",
        )
        db.add(device)
        db.flush()
        if unit_code:
            detail = f"{detail}；按百米单元 {unit_code} 外包操作"

        item = ControlItem(
            permit_id=permit.id,
            revision_id=rev.id,
            category=category,
            name=name,
            detail=detail,
            position_m=position,
            entrance_id=entrance.id if entrance else None,
            device_id=device.id,
            required=True,
            status="pending",
        )
        db.add(item)
        db.flush()
        items.append(item)
        return item

    ws, we = permit.work_start_m, permit.work_end_m

    # 1) 警示：上游 150m 防护段内逐项设置
    warning_layout = [
        (ws - 150, "前方施工 150m 预告警示牌", "作业区前 150m 防护起点，一级预告"),
        (ws - 80, "限速/车道合并警示牌", "上游过渡段前限速与合流诱导"),
        (max(0, ws - 30), "导向箭头与警示灯", "上游过渡段渠化诱导"),
    ]
    for pos, name, detail in warning_layout:
        if pos < 0:
            continue
        add_item("warning", name, pos, f"{chainage_label(pos)}：{detail}", device_kind="sign")

    # 2) 隔离：上游过渡、连续作业区、下游收口
    isolation_layout = [
        (ws, "上游过渡段锥桶/导流隔离", f"{chainage_label(ws)} 起封闭 {permit.lane_no} 车道"),
        ((ws + we) // 2, "作业区连续隔离护栏", f"沿 {chainage_label(ws)}–{chainage_label(we)} 连续隔离"),
        (we, "下游收口隔离/解除标志", f"{chainage_label(we)} 作业区终点收口"),
    ]
    for pos, name, detail in isolation_layout:
        add_item("isolation", name, pos, detail, device_kind="isolation")

    # 3) 入口告知：所有落在“实际组织后控制区间”内的入口，一个都不能漏
    entrances = list(
        db.query(Entrance)
        .filter(Entrance.road_id == permit.road_id)
        .order_by(Entrance.chainage_m)
    )
    for ent in entrances:
        if rev.control_start <= ent.chainage_m < rev.control_end:
            add_item(
                "entrance_notice",
                f"{ent.name} 入口告知与管控确认",
                ent.chainage_m,
                f"{chainage_label(ent.chainage_m)} 落入实际控制范围 "
                f"{chainage_label(rev.control_start)}–{chainage_label(rev.control_end)}，"
                "必须完成入口告知/拦截并取得确认",
                entrance=ent,
                device_kind="entrance",
            )

    db.flush()
    return items


def assign_item_zones(db: Session, permit: Permit, revision_no: int) -> None:
    """把清单条目挂到覆盖其位置的原子区段上，便于界面按区段核对。"""
    rev = next(r for r in permit.revisions if r.revision_no == revision_no)
    from ..models import ControlZone

    zones = list(db.query(ControlZone).filter(ControlZone.road_id == permit.road_id))
    for item in rev.items:
        if item.position_m is None:
            continue
        for z in zones:
            if z.start_m <= item.position_m < z.end_m:
                item.zone_id = z.id
                break
