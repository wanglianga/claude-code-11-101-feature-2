"""控制区段引用对账与共享防护组计算。

核心不变量：
- ControlZone 按所有“生效修订”的控制区间端点原子切分；
- 每个 ZoneRef 代表某份许可修订对该区段的引用；
- 只要还存在未释放的其他引用，区段就必须保持封闭，不能随某一份申请解除。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ControlRevision, ControlZone, Permit, ZoneRef
from .geometry import Interval, atomic_segments

# 这些状态下许可的当前修订仍然实际占用道路控制资源
EFFECTIVE_PERMIT_STATUSES = ("approved", "active", "withdrawn")


def effective_revisions(db: Session, road_id: int | None = None) -> list[ControlRevision]:
    stmt = (
        select(ControlRevision)
        .join(Permit, Permit.id == ControlRevision.permit_id)
        .where(
            ControlRevision.status == "current",
            Permit.status.in_(EFFECTIVE_PERMIT_STATUSES),
        )
    )
    if road_id is not None:
        stmt = stmt.where(Permit.road_id == road_id)
    return list(db.scalars(stmt).all())


def reconcile_zones(db: Session, road_id: int) -> list[ControlZone]:
    """根据当前所有生效修订，重建/对账原子区段与引用。"""
    revs = effective_revisions(db, road_id)
    rev_intervals: list[tuple[int, Interval]] = [
        (r.id, Interval(r.control_start, r.control_end)) for r in revs
    ]
    rev_map = {r.id: r for r in revs}

    segments = atomic_segments([iv for _, iv in rev_intervals])
    desired: dict[tuple[int, int], set[int]] = {}
    for seg in segments:
        refs: set[int] = set()
        mid = (seg.start + seg.end) / 2
        for rev_id, iv in rev_intervals:
            if iv.contains(mid):
                refs.add(rev_id)
        # 没有任何生效修订覆盖的段是“空隙”，不得创建为控制区段
        if refs:
            desired[(seg.start, seg.end)] = refs

    existing = {
        (z.start_m, z.end_m): z
        for z in db.scalars(
            select(ControlZone).where(ControlZone.road_id == road_id)
        ).all()
    }

    desired_zones: list[ControlZone] = []
    now = datetime.now()

    for (s, e), rev_ids in desired.items():
        zone = existing.get((s, e))
        if zone is None:
            zone = ControlZone(road_id=road_id, start_m=s, end_m=e, status="active")
            db.add(zone)
            db.flush()
        else:
            if zone.status != "active":
                zone.status = "active"
                zone.released_at = None

        active_refs = {
            ref.revision_id: ref
            for ref in zone.refs
            if ref.released_at is None
        }
        all_refs = {ref.revision_id: ref for ref in zone.refs}

        for rev_id in rev_ids:
            if rev_id in active_refs:
                continue
            if rev_id in all_refs:
                ref = all_refs[rev_id]
                ref.released_at = None
            else:
                rev = rev_map[rev_id]
                db.add(
                    ZoneRef(
                        zone_id=zone.id,
                        permit_id=rev.permit_id,
                        revision_id=rev_id,
                    )
                )
        for rev_id, ref in active_refs.items():
            if rev_id not in rev_ids:
                ref.released_at = now

        desired_zones.append(zone)

    # 不再被需要的旧区段：
    # - 若仍与新的期望区段重叠，说明只是原子边界被重新切分（如新增重叠申请），
    #   旧粗粒度区段从未物理解除，直接删除并按新边界重建；
    # - 若与所有期望区段都不重叠（许可撤销/通车释放），标记 released 留存用于展示。
    desired_keys = set(desired)
    desired_ivs = [Interval(s, e) for (s, e) in desired_keys]
    for key, zone in existing.items():
        if key in desired_keys:
            continue
        overlaps_new = any(
            zone.start_m < iv.end and iv.start < zone.end_m for iv in desired_ivs
        )
        if overlaps_new:
            db.delete(zone)
            continue
        now2 = datetime.now()
        for ref in zone.refs:
            if ref.released_at is None:
                ref.released_at = now2
        active_left = [r for r in zone.refs if r.released_at is None]
        if not active_left:
            zone.status = "released"
            if zone.released_at is None:
                zone.released_at = now2
        else:
            zone.status = "active"

    db.flush()
    return desired_zones


def active_zone_refs_for_revision(db: Session, revision_id: int) -> list[ZoneRef]:
    return list(
        db.scalars(
            select(ZoneRef).where(
                ZoneRef.revision_id == revision_id,
                ZoneRef.released_at.is_(None),
            )
        ).all()
    )


def sharing_group_permit_ids(db: Session, anchor_permit_id: int) -> set[int]:
    """通过“存在共同有效引用的区段”求连通闭包，得到联合通车组。"""
    # zone -> active permit ids
    rows = db.execute(
        select(ZoneRef.zone_id, ZoneRef.permit_id).where(ZoneRef.released_at.is_(None))
    ).all()
    zone_to_permits: dict[int, set[int]] = {}
    permit_to_zones: dict[int, set[int]] = {}
    for zone_id, permit_id in rows:
        zone_to_permits.setdefault(zone_id, set()).add(permit_id)
        permit_to_zones.setdefault(permit_id, set()).add(zone_id)

    if anchor_permit_id not in permit_to_zones:
        return {anchor_permit_id}

    seen_permits: set[int] = set()
    stack = [anchor_permit_id]
    while stack:
        pid = stack.pop()
        if pid in seen_permits:
            continue
        seen_permits.add(pid)
        for zid in permit_to_zones.get(pid, ()):
            for other in zone_to_permits.get(zid, ()):
                if other not in seen_permits:
                    stack.append(other)
    return seen_permits


def other_permit_references(
    db: Session, permit: Permit
) -> list[dict]:
    """列出仍在引用本许可所在区段的“其他许可”，用于阻塞提示。"""
    if permit.current_revision == 0:
        return []
    rev = next((r for r in permit.revisions if r.revision_no == permit.current_revision), None)
    if rev is None:
        return []
    refs = active_zone_refs_for_revision(db, rev.id)
    blockers: dict[int, dict] = {}
    for ref in refs:
        zone = db.get(ControlZone, ref.zone_id)
        for other in zone.refs:
            if other.released_at is not None or other.permit_id == permit.id:
                continue
            op = db.get(Permit, other.permit_id)
            if op is None or op.status == "opened":
                continue
            entry = blockers.setdefault(
                op.id,
                {
                    "permit_id": op.id,
                    "code": op.code,
                    "title": op.title,
                    "status": op.status,
                    "zones": [],
                },
            )
            entry["zones"].append(
                {
                    "zone_id": zone.id,
                    "start_m": zone.start_m,
                    "end_m": zone.end_m,
                }
            )
    return list(blockers.values())
