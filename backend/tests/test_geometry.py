"""几何与两种控制组织方式的纯函数校验（题目给定算例）。"""
from app.services.geometry import (
    Interval,
    merge_intervals,
    organize_interval,
    outward_round_100,
    protection_interval,
)


def test_protection_intervals_match_problem():
    a = protection_interval(2000, 2400, 150)
    b = protection_interval(2600, 2900, 150)
    assert (a.start, a.end) == (1850, 2550)
    assert (b.start, b.end) == (2450, 3050)


def test_precise_union_length_is_1200():
    _, a = organize_interval(2000, 2400, "precise")
    _, b = organize_interval(2600, 2900, "precise")
    union = merge_intervals([a, b])
    assert union == [Interval(1850, 3050)]
    assert sum(i.length for i in union) == 1200
    # 共享段恰为 2450–2550
    assert a.overlaps(b)
    shared = Interval(max(a.start, b.start), min(a.end, b.end))
    assert (shared.start, shared.end, shared.length) == (2450, 2550, 100)


def test_unit100_outsourcing_matches_problem():
    raw_a = protection_interval(2000, 2400, 150)
    raw_b = protection_interval(2600, 2900, 150)
    a = outward_round_100(raw_a)
    b = outward_round_100(raw_b)
    assert (a.start, a.end) == (1800, 2600)
    assert (b.start, b.end) == (2400, 3100)
    union = merge_intervals([a, b])
    assert sum(i.length for i in union) == 1300
    shared = Interval(max(a.start, b.start), min(a.end, b.end))
    assert (shared.start, shared.end, shared.length) == (2400, 2600, 200)


def test_entrance_1820_different_handling():
    ent = 1820
    _, precise_a = organize_interval(2000, 2400, "precise")
    _, unit_a = organize_interval(2000, 2400, "unit100")
    assert precise_a.contains(ent) is False   # 1850 起，1820 在外
    assert unit_a.contains(ent) is True        # 外包到 1800，1820 被实际封闭


def test_atomic_segments_split_shared_part():
    from app.services.geometry import atomic_segments

    _, a = organize_interval(2000, 2400, "precise")
    _, b = organize_interval(2600, 2900, "precise")
    segs = atomic_segments([a, b])
    assert [(s.start, s.end) for s in segs] == [
        (1850, 2450),
        (2450, 2550),
        (2550, 3050),
    ]
