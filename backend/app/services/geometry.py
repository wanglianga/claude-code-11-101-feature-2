"""Chainage（米制桩号）几何与两种控制组织策略的纯函数。

题目给定算例：
- A 作业 K2+000–K2+400（2000–2400），防护 1850–2550
- B 作业 K2+600–K2+900（2600–2900），防护 2450–3050
- 精确分段联合长度 1200 米；百米外包后 1800–2600 / 2400–3100，联合 1300 米
- K1+820 入口在两种策略下告知处理不同
"""
from __future__ import annotations

from dataclasses import dataclass

HALF_OPEN = True  # 区间统一用 [start, end) 半开区间，端点相接不算重叠


@dataclass(frozen=True)
class Interval:
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError(f"非法区间: [{self.start}, {self.end})")

    @property
    def length(self) -> int:
        return self.end - self.start

    def contains(self, pos: float) -> bool:
        return self.start <= pos < self.end

    def overlaps(self, other: "Interval") -> bool:
        return self.start < other.end and other.start < self.end

    def to_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "length": self.length}


def protection_interval(
    work_start: int,
    work_end: int,
    padding: int = 150,
    road_length: int | None = None,
) -> Interval:
    """作业区前后各 padding 米的最小理论防护区间。"""
    start = max(0, work_start - padding)
    end = work_end + padding
    if road_length is not None:
        end = min(road_length, end)
    return Interval(start, end)


def outward_round_100(interval: Interval, unit: int = 100) -> Interval:
    """向外取整到固定控制单元边界（100 米）。

    1850 -> 1800（向下外包），2550 -> 2600（向上外包）。
    恰好落在整百米边界时不额外扩张。
    """
    start = (interval.start // unit) * unit
    end = interval.end if interval.end % unit == 0 else (interval.end // unit + 1) * unit
    return Interval(start, end)


def organize_interval(
    work_start: int,
    work_end: int,
    strategy: str = "precise",
    padding: int = 150,
    unit: int = 100,
    road_length: int | None = None,
) -> tuple[Interval, Interval]:
    """返回 (理论防护区间, 按策略组织后的实际控制区间)。"""
    theo = protection_interval(work_start, work_end, padding, road_length)
    if strategy == "unit100":
        organized = outward_round_100(theo, unit)
        if road_length is not None:
            organized = Interval(organized.start, min(road_length, organized.end))
        return theo, organized
    if strategy != "precise":
        raise ValueError(f"未知控制组织策略: {strategy}")
    return theo, theo


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    """合并相交（含相接）区间，返回并集。"""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda i: (i.start, i.end))
    merged: list[Interval] = [Interval(ordered[0].start, ordered[0].end)]
    for cur in ordered[1:]:
        last = merged[-1]
        if cur.start <= last.end:
            merged[-1] = Interval(last.start, max(last.end, cur.end))
        else:
            merged.append(Interval(cur.start, cur.end))
    return merged


def union_length(intervals: list[Interval]) -> int:
    return sum(i.length for i in merge_intervals(intervals))


def atomic_segments(intervals: list[Interval]) -> list[Interval]:
    """按所有端点切出原子区段（用于精确引用计数）。

    例如 [1850,2550) 与 [2450,3050) ->
    [1850,2450), [2450,2550), [2550,3050)
    """
    if not intervals:
        return []
    points = sorted({p for iv in intervals for p in (iv.start, iv.end)})
    return [Interval(points[i], points[i + 1]) for i in range(len(points) - 1)]


def covering_intervals(
    segment: Interval, intervals: list[tuple[int, Interval]]
) -> list[int]:
    """返回覆盖该原子区段（用中点判定）的带 id 区间主键列表。"""
    mid = (segment.start + segment.end) / 2
    return [ref_id for ref_id, iv in intervals if iv.contains(mid)]


def chainage_label(m: int) -> str:
    """米数转 K 桩号标签：1820 -> K1+820。"""
    return f"K{m // 1000}+{m % 1000:03d}"
