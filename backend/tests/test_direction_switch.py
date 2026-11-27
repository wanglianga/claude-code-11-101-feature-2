"""方向切换办理（A/B 可隔离段）互锁与题面全部异常场景的接口级验证。

覆盖：
- 题面时间算例：整条方案第 6 分钟恢复；分段方案第 1 分钟 B 支路、第 6 分钟全线；
- 不允许用总剩余车数替代各段状态（B 可在 A 有车时先反向）；
- B 已先反向后 A 清空确认被推翻 + 旧阶段标志回执 stale_phase；
- 段间门关闭失败 -> 阻塞分段，可人工确认或回退整条；
- 切换后操作员取消：现场不回滚、历史不抹除、晚到开门回执 stale_phase；
- 取消后安全回切必须重走互锁；
- 两人同时发相反方向命令：乐观锁/行锁保证只有一个成功；
- 缺号 / 计数不平 / 断联 -> 该段 unknown，推进时间不自动归零；
- 旧阶段入车事件 stale_phase，不进入当前占用。
"""
import threading

import pytest
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import User
from app.services import direction as svc

BASE = "/api/direction-switch"


# ---------------------------------------------------------------- 辅助


def ds_state(client):
    r = client.get(f"{BASE}/state")
    assert r.status_code == 200, r.text
    return r.json()


def reset_ds(client, h_field, gate_state="closed"):
    r = client.post(f"{BASE}/sim/reset", headers=h_field, json={"gate_state": gate_state})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    return st["order"]["id"], st


def strategy(client, h, oid, name, version=None):
    body = {"strategy": name}
    if version is not None:
        body["expected_version"] = version
    r = client.post(f"{BASE}/orders/{oid}/strategy", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["state"]


def close_entrances(client, h, oid):
    r = client.post(f"{BASE}/orders/{oid}/close-entrances", headers=h, json={})
    assert r.status_code == 200, r.text
    return r.json()["state"]


def confirm_clear(client, h, oid, seg, allow_fail=False):
    r = client.post(f"{BASE}/orders/{oid}/segments/{seg}/confirm-clear",
                    headers=h, json={"note": "现场核对为空"})
    if allow_fail:
        return r
    assert r.status_code == 200, r.text
    return r.json()["state"]


def switch_sign(client, h, oid, seg):
    r = client.post(f"{BASE}/orders/{oid}/segments/{seg}/switch-sign", headers=h, json={})
    assert r.status_code == 200, r.text
    return r.json()["state"]


def advance(client, h, minutes):
    r = client.post(f"{BASE}/sim/advance", headers=h, json={"minutes": minutes})
    assert r.status_code == 200, r.text
    return r.json()["state"], r.json()["summary"]


def act_device(client, h, oid, code, action, allow_fail=False):
    r = client.post(f"{BASE}/orders/{oid}/devices/{code}/act",
                    headers=h, json={"action": action})
    if allow_fail:
        return r
    assert r.status_code == 200, r.text
    return r.json()["state"]


def seg_state(st, code):
    return next(s for s in st["segments"] if s["code"] == code)


def dev_state(st, code):
    return next(d for d in st["devices"] if d["code"] == code)


# ---------------------------------------------------------------- 初始场景


def test_seed_scene_matches_example(client, auth):
    h = auth("field")
    _, st = reset_ds(client, h)
    assert st["order"]["clock_min"] == 0
    a, b = seg_state(st, "A"), seg_state(st, "B")
    assert a["inside_count"] == 2 and a["occupancy_state"] == "occupied"
    assert b["inside_count"] == 0 and b["occupancy_state"] == "empty_detected"
    assert dev_state(st, "GATE_AB")["confirmed_state"] == "closed"
    assert dev_state(st, "ENT_A")["confirmed_state"] == "open"
    assert dev_state(st, "ENT_B")["confirmed_state"] == "open"
    assert a["field_direction"] == "west" and b["field_direction"] == "west"
    assert st["order"]["requested_direction"] == "east"
    assert st["next_action"]["key"] == "choose_strategy"


# ---------------------------------------------------------------- 整条方案时间算例


def test_whole_strategy_recovers_at_minute_6(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)

    st = strategy(client, h, oid, "whole")
    assert st["next_action"]["key"] == "close_entrances"

    st = close_entrances(client, h, oid)
    assert dev_state(st, "ENT_A")["confirmed_state"] == "closed"
    assert dev_state(st, "ENT_B")["confirmed_state"] == "closed"

    # 第 5 分钟 A 两车全部按原方向驶离
    st, summary = advance(client, h, 5)
    assert {x["vehicle_ref"] for x in summary["exited"]} == {"云A·1001", "云A·1002"}
    assert st["order"]["clock_min"] == 5
    assert seg_state(st, "A")["occupancy_state"] == "empty_detected"

    confirm_clear(client, h, oid, "A")
    st = confirm_clear(client, h, oid, "B")

    r = client.post(f"{BASE}/orders/{oid}/switch-whole-sign", headers=h, json={})
    assert r.status_code == 200, r.text

    # 标志切换需 1 分钟：推进到第 6 分钟才确认
    st, _ = advance(client, h, 1)
    assert st["order"]["clock_min"] == 6
    assert seg_state(st, "A")["field_direction"] == "east"
    assert seg_state(st, "B")["field_direction"] == "east"

    r = client.post(f"{BASE}/orders/{oid}/reopen-entrances", headers=h, json={})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["order"]["status"] == "completed"
    assert st["order"]["completed_at_min"] == 6
    # 整条方案不提前开放 B 支路
    assert st["order"]["branch_service_at_min"] is None
    assert st["next_action"]["key"] == "done"


def test_whole_branch_cannot_open_early(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    strategy(client, h, oid, "whole")
    close_entrances(client, h, oid)
    confirm_clear(client, h, oid, "B")
    switch_sign(client, h, oid, "B")
    st, _ = advance(client, h, 1)
    assert seg_state(st, "B")["field_direction"] == "east"
    # 整条方案第 1 分钟也不许提前开放 B 支路
    r = client.post(f"{BASE}/orders/{oid}/devices/BR_B/act",
                    headers=h, json={"action": "open"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "whole_branch_waits"


# ---------------------------------------------------------------- 分段方案时间算例


def test_segmented_branch_minute1_full_minute6(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    strategy(client, h, oid, "segmented")
    close_entrances(client, h, oid)

    # 段间门初始已确认关闭；B 已空 -> 确认 B 清空 -> 切 B 标志
    st = confirm_clear(client, h, oid, "B")
    assert st["next_action"]["key"] == "switch_sign_B"
    switch_sign(client, h, oid, "B")
    st, _ = advance(client, h, 1)
    assert seg_state(st, "B")["field_direction"] == "east"
    assert st["order"]["clock_min"] == 1

    # 第 1 分钟开放 B 独立支路
    st = act_device(client, h, oid, "BR_B", "open")
    assert st["order"]["branch_service_at_min"] == 1

    # A 仍为原方向(west)、有车；此时开段间门必须被相反方向互锁拦截
    r = client.post(f"{BASE}/orders/{oid}/devices/GATE_AB/act",
                    headers=h, json={"action": "open"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] in (
        "opposite_directions_gate_blocked", "recheck_required")

    # A 第 5 分钟清空
    st, _ = advance(client, h, 4)
    assert st["order"]["clock_min"] == 5
    confirm_clear(client, h, oid, "A")
    switch_sign(client, h, oid, "A")
    st, _ = advance(client, h, 1)
    assert st["order"]["clock_min"] == 6
    assert seg_state(st, "A")["field_direction"] == "east"

    # 联通前重新核对两边方向，再开门
    r = client.post(f"{BASE}/orders/{oid}/recheck", headers=h, json={})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["order"]["connection_rechecked"] is True

    st = act_device(client, h, oid, "GATE_AB", "open")
    assert st["order"]["full_connected_at_min"] == 6

    r = client.post(f"{BASE}/orders/{oid}/reopen-entrances", headers=h, json={})
    assert r.status_code == 200
    st = r.json()["state"]
    assert st["order"]["status"] == "completed"
    assert st["order"]["completed_at_min"] == 6
    assert st["order"]["branch_service_at_min"] == 1
    assert st["order"]["full_connected_at_min"] == 6


# ---------------------------------------------------------------- 互锁门禁


def test_switch_requires_closed_entrance_and_clear(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)

    # 未选方案
    r = client.post(f"{BASE}/orders/{oid}/segments/B/switch-sign",
                    headers=h, json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "strategy_required"

    strategy(client, h, oid, "segmented")

    # 入口未关：清空确认被拒
    r = confirm_clear(client, h, oid, "B", allow_fail=True)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "entrance_not_closed"

    # 入口未关：标志切换互锁不满足，缺失项含 entrance
    r = client.post(f"{BASE}/orders/{oid}/segments/B/switch-sign",
                    headers=h, json={})
    assert r.status_code == 409
    codes = {m["code"] for m in r.json()["detail"]["missing"]}
    assert "entrance_not_closed" in codes

    close_entrances(client, h, oid)
    # A 有车：不能确认清空
    r = confirm_clear(client, h, oid, "A", allow_fail=True)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_empty"


# ---------------------------------------------------------------- B 先反向，A 清空被推翻


def test_b_reversed_then_a_clear_overturned_and_stale_sign(client, db, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    strategy(client, h, oid, "segmented")
    close_entrances(client, h, oid)
    confirm_clear(client, h, oid, "B")
    switch_sign(client, h, oid, "B")
    st, _ = advance(client, h, 1)
    st = act_device(client, h, oid, "BR_B", "open")
    assert st["order"]["branch_service_at_min"] == 1

    advance(client, h, 4)  # -> 第 5 分钟，A 台账为空
    st = confirm_clear(client, h, oid, "A")
    assert seg_state(st, "A")["clear_status"] == "confirmed"
    phase_after_clear = st["order"]["phase"]

    # 下发 A 标志切换（第 1 阶段，待 1 分钟确认）
    st = switch_sign(client, h, oid, "A")
    pending_sign = next(c for c in st["commands"]
                        if c["action"] == "switch_sign" and c["status"] == "pending")
    assert pending_sign["phase"] == phase_after_clear

    # 突发：又一辆未掌握的车进入 A（当前阶段事件）-> 清空确认被推翻 + phase 栅栏
    r = client.post(f"{BASE}/sim/vehicle-event", headers=h,
                    json={"segment": "A", "kind": "entry", "vehicle_ref": "云A·9999"})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    a = seg_state(st, "A")
    assert a["clear_status"] == "overturned"
    assert a["occupancy_state"] == "occupied" and a["inside_count"] == 1
    assert st["order"]["phase"] == phase_after_clear + 1
    # B 已反向 + 支路服务不受影响
    assert seg_state(st, "B")["field_direction"] == "east"
    assert st["order"]["branch_service_at_min"] == 1

    # 旧阶段的 A 标志“成功回执”晚到 -> stale_phase，A 方向不变
    r = client.post(f"{BASE}/commands/{pending_sign['id']}/respond",
                    headers=h, json={"result": "confirmed"})
    assert r.status_code == 200
    assert r.json()["disposition"] == "stale_phase"
    st = ds_state(client)
    assert seg_state(st, "A")["field_direction"] == "west"

    # 相反方向仍不能开门
    r = client.post(f"{BASE}/orders/{oid}/devices/GATE_AB/act",
                    headers=h, json={"action": "open"})
    assert r.status_code == 409

    # 可执行恢复：继续清空这辆车 -> 重新确认 -> 重新切换 -> 第 6 分钟联通
    r = client.post(f"{BASE}/sim/drain", headers=h,
                    json={"segment": "A", "count": 1})
    assert r.status_code == 200
    st = r.json()["state"]
    assert seg_state(st, "A")["occupancy_state"] == "empty_detected"

    st = confirm_clear(client, h, oid, "A")
    assert seg_state(st, "A")["clear_phase"] == st["order"]["phase"]
    switch_sign(client, h, oid, "A")
    st, _ = advance(client, h, 1)
    assert seg_state(st, "A")["field_direction"] == "east"

    client.post(f"{BASE}/orders/{oid}/recheck", headers=h, json={})
    st = act_device(client, h, oid, "GATE_AB", "open")
    assert st["order"]["full_connected_at_min"] is not None

    # 历史事件只增不减，且能查到 stale_phase 回执
    db.expire_all()
    from app.models import DsReceipt, DsVehicleEvent
    assert db.query(DsVehicleEvent).count() >= 8
    assert db.query(DsReceipt).filter_by(disposition="stale_phase").count() >= 1


# ---------------------------------------------------------------- 段间门关闭失败


def test_gate_close_failure_blocks_segmented_then_fallback_whole(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h, gate_state="open")

    r = client.put(f"{BASE}/orders/{oid}/devices/GATE_AB/sim-config",
                   headers=h, json={"sim_mode": "auto_reject"})
    assert r.status_code == 200

    strategy(client, h, oid, "segmented")
    # 关门指令本身 200 受理，但模拟设备回 rejected -> 门进入 fault
    st = act_device(client, h, oid, "GATE_AB", "close")
    g = dev_state(st, "GATE_AB")
    assert g["state"] == "fault" and g["last_result"] == "rejected"
    codes = {b["code"] for b in st["blockers"]}
    assert "gate_close_failed" in codes
    assert st["next_action"]["key"] == "retry_gate"

    # 分段 B 切换仍被门未关闭拦截
    close_entrances(client, h, oid)
    confirm_clear(client, h, oid, "B")
    r = client.post(f"{BASE}/orders/{oid}/segments/B/switch-sign",
                    headers=h, json={})
    assert r.status_code == 409
    assert any(m["code"] == "gate_not_closed" for m in r.json()["detail"]["missing"])

    # 可执行兜底：改用整条方案（不依赖段间门），仍可在第 6 分钟完成
    st = strategy(client, h, oid, "whole")
    assert all(b["code"] != "gate_close_failed" for b in st["blockers"])
    st, _ = advance(client, h, 5)
    confirm_clear(client, h, oid, "A")
    confirm_clear(client, h, oid, "B")
    r = client.post(f"{BASE}/orders/{oid}/switch-whole-sign", headers=h, json={})
    assert r.status_code == 200, r.text
    advance(client, h, 1)
    r = client.post(f"{BASE}/orders/{oid}/reopen-entrances", headers=h, json={})
    assert r.status_code == 200
    assert r.json()["state"]["order"]["completed_at_min"] == 6


def test_gate_manual_confirm_recovers_segmented(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h, gate_state="open")
    strategy(client, h, oid, "segmented")

    # 模拟器设为人工：关门指令挂起，再由人工现场确认关闭
    client.put(f"{BASE}/orders/{oid}/devices/GATE_AB/sim-config",
               headers=h, json={"sim_mode": "manual"})
    r = client.post(f"{BASE}/orders/{oid}/devices/GATE_AB/act",
                    headers=h, json={"action": "close"})
    assert r.status_code == 200
    assert dev_state(r.json()["state"], "GATE_AB")["pending"] is True

    r = client.post(f"{BASE}/orders/{oid}/devices/GATE_AB/manual-confirm",
                    headers=h, json={"state": "closed", "note": "现场目检门已落锁"})
    assert r.status_code == 200, r.text
    assert dev_state(r.json()["state"], "GATE_AB")["confirmed_state"] == "closed"


# ---------------------------------------------------------------- 取消 / 晚到开门回执 / 回切


def _drive_to_gate_pending(client, h, oid):
    strategy(client, h, oid, "segmented")
    close_entrances(client, h, oid)
    confirm_clear(client, h, oid, "B")
    switch_sign(client, h, oid, "B")
    advance(client, h, 1)
    act_device(client, h, oid, "BR_B", "open")
    advance(client, h, 4)
    confirm_clear(client, h, oid, "A")
    switch_sign(client, h, oid, "A")
    advance(client, h, 1)
    client.post(f"{BASE}/orders/{oid}/recheck", headers=h, json={})
    # 段间门改人工，使开门指令挂起
    client.put(f"{BASE}/orders/{oid}/devices/GATE_AB/sim-config",
               headers=h, json={"sim_mode": "manual"})
    r = client.post(f"{BASE}/orders/{oid}/devices/GATE_AB/act",
                    headers=h, json={"action": "open"})
    assert r.status_code == 200
    return ds_state(client)


def test_cancel_after_switch_keeps_field_and_history_and_stales_gate(client, db, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    st = _drive_to_gate_pending(client, h, oid)
    assert seg_state(st, "A")["field_direction"] == "east"
    assert seg_state(st, "B")["field_direction"] == "east"
    gate_cmd = next(c for c in st["commands"]
                    if c["device_code"] == "GATE_AB" and c["status"] == "pending")

    events_before = db.query(__import__("app.models", fromlist=["DsVehicleEvent"]).DsVehicleEvent).count()

    r = client.post(f"{BASE}/orders/{oid}/cancel", headers=h,
                    json={"reason": "调度员误发，操作员取消"})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["order"]["status"] == "canceled_hold"
    assert st["order"]["phase"] == 2
    # 现场方向不回滚
    assert seg_state(st, "A")["field_direction"] == "east"
    assert seg_state(st, "B")["field_direction"] == "east"

    # 取消后普通控制被拒，只能回切/人工终结
    r = client.post(f"{BASE}/orders/{oid}/recheck", headers=h, json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "canceled_hold"

    # 旧阶段开门成功回执晚到 -> stale_phase，门不会被打开
    r = client.post(f"{BASE}/commands/{gate_cmd['id']}/respond",
                    headers=h, json={"result": "confirmed", "note": "很晚才到的开门回执"})
    assert r.status_code == 200
    assert r.json()["disposition"] == "stale_phase"
    st = ds_state(client)
    assert dev_state(st, "GATE_AB")["confirmed_state"] == "closed"

    # 历史实际通行未被抹除
    db.expire_all()
    from app.models import DsVehicleEvent
    assert db.query(DsVehicleEvent).count() == events_before

    # 人工复核终结可执行，历史仍在
    r = client.post(f"{BASE}/orders/{oid}/manual-close", headers=h,
                    json={"note": "夜间另行组织人工导流"})
    assert r.status_code == 200
    assert r.json()["state"]["order"]["status"] == "closed_manual"
    assert db.query(DsVehicleEvent).count() == events_before


def test_cancel_then_safe_rollback_rewalks_interlock(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    strategy(client, h, oid, "segmented")
    close_entrances(client, h, oid)
    confirm_clear(client, h, oid, "B")
    switch_sign(client, h, oid, "B")
    st, _ = advance(client, h, 1)
    st = act_device(client, h, oid, "BR_B", "open")  # B 已反向且支路开放

    r = client.post(f"{BASE}/orders/{oid}/cancel", headers=h, json={"reason": "取消"})
    assert r.status_code == 200

    # 发起安全回切：目标原方向 west，方案回落 whole，phase 再推进
    r = client.post(f"{BASE}/orders/{oid}/rollback", headers=h, json={})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["order"]["status"] == "rolling_back"
    assert st["order"]["requested_direction"] == "west"
    assert st["order"]["strategy"] == "whole"

    # 旧清空确认在新阶段无效；A 仍有 2 车 -> 先推进清空
    st, _ = advance(client, h, 4)  # 到第 5 分钟
    confirm_clear(client, h, oid, "A")
    confirm_clear(client, h, oid, "B")

    # B 支路此前开过：回切标志前必须重新封闭
    assert dev_state(ds_state(client), "BR_B")["confirmed_state"] == "open"
    st = act_device(client, h, oid, "BR_B", "close")
    assert dev_state(st, "BR_B")["confirmed_state"] == "closed"

    r = client.post(f"{BASE}/orders/{oid}/switch-whole-sign", headers=h, json={})
    assert r.status_code == 200, r.text
    st, _ = advance(client, h, 1)
    # B 由 east 回 west；A 本来就还是 west
    assert seg_state(st, "B")["field_direction"] == "west"
    assert seg_state(st, "A")["field_direction"] == "west"

    r = client.post(f"{BASE}/orders/{oid}/reopen-entrances", headers=h, json={})
    assert r.status_code == 200
    assert r.json()["state"]["order"]["status"] == "completed"
    assert r.json()["state"]["order"]["requested_direction"] == "west"


# ---------------------------------------------------------------- 并发相反命令


def test_optimistic_lock_rejects_second_opposite_command(client, auth):
    h_disp = auth("dispatcher")
    h_crew = auth("crew")
    oid, st = reset_ds(client, h_disp)
    assert st["order"]["version"] == 1

    # 班组长无权下发方向命令
    r = client.post(f"{BASE}/orders/{oid}/request-direction",
                    headers=h_crew, json={"target_direction": "east",
                                          "expected_version": 1})
    assert r.status_code == 403

    r1 = client.post(f"{BASE}/orders/{oid}/request-direction", headers=h_disp,
                     json={"target_direction": "east", "expected_version": 1})
    assert r1.status_code == 200
    assert r1.json()["state"]["order"]["version"] == 2

    # 另一人仍基于 v1 下发相反的 west -> 版本冲突，其意图不生效
    r2 = client.post(f"{BASE}/orders/{oid}/request-direction", headers=h_disp,
                     json={"target_direction": "west", "expected_version": 1})
    assert r2.status_code == 409
    assert r2.json()["detail"]["code"] == "version_conflict"
    assert r2.json()["detail"]["current_version"] == 2

    st = ds_state(client)
    assert st["order"]["requested_direction"] == "east"

    # 基于最新版本可改向
    r3 = client.post(f"{BASE}/orders/{oid}/request-direction", headers=h_disp,
                     json={"target_direction": "west", "expected_version": 2})
    assert r3.status_code == 200
    assert r3.json()["state"]["order"]["requested_direction"] == "west"


def test_truly_concurrent_opposite_commands_only_one_wins(client, db, auth):
    h = auth("dispatcher")
    oid, _ = reset_ds(client, h)  # version=1

    barrier = threading.Barrier(2)
    outcomes = []

    def worker(target):
        s = SessionLocal()
        try:
            u = s.query(User).filter_by(username="dispatcher").first()
            barrier.wait(timeout=5)
            try:
                o = svc.request_direction(s, oid, u, target, 1)
                outcomes.append(("ok", o.requested_direction, o.version))
            except HTTPException as e:
                outcomes.append(("conflict", e.status_code,
                                 e.detail.get("code") if isinstance(e.detail, dict) else None))
        finally:
            s.close()

    t1 = threading.Thread(target=worker, args=("east",))
    t2 = threading.Thread(target=worker, args=("west",))
    t1.start(); t2.start(); t1.join(); t2.join()

    oks = [o for o in outcomes if o[0] == "ok"]
    conflicts = [o for o in outcomes if o[0] == "conflict"]
    assert len(oks) == 1 and len(conflicts) == 1, outcomes
    assert conflicts[0][1] == 409 and conflicts[0][2] == "version_conflict"

    db.expire_all()
    from app.models import DsOrder
    final = db.get(DsOrder, oid)
    assert final.version == 2
    assert final.requested_direction == oks[0][1]  # 胜者方向落库，相反命令未生效


# ---------------------------------------------------------------- 未知 / 异常


def test_offline_segment_stays_unknown_even_after_time(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)

    r = client.post(f"{BASE}/sim/feed", headers=h,
                    json={"segment": "A", "state": "offline"})
    assert r.status_code == 200
    a = seg_state(r.json()["state"], "A")
    assert a["occupancy_state"] == "unknown" and a["inside_count"] is None
    assert a["integrity"] == "offline"

    # 推进很久：仍 unknown，绝不超时归零
    st, _ = advance(client, h, 30)
    a = seg_state(st, "A")
    assert a["occupancy_state"] == "unknown" and a["inside_count"] is None

    # 人工复核清点 0 辆后才可判空（先选方案并关入口）
    strategy(client, h, oid, "whole")
    close_entrances(client, h, oid)
    r = client.post(f"{BASE}/orders/{oid}/segments/A/reconcile", headers=h,
                    json={"actual_count": 0, "note": "人工逐车检查，A 无车"})
    assert r.status_code == 200
    a = seg_state(r.json()["state"], "A")
    assert a["occupancy_state"] == "empty_detected" and a["basis"] == "manual"
    st = confirm_clear(client, h, oid, "A")
    assert seg_state(st, "A")["clear_status"] == "confirmed"


def test_sequence_gap_then_backfill_recovers(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)

    # 下一个序号应为 3，故意注入 #4 -> 缺号 #3
    r = client.post(f"{BASE}/sim/vehicle-event", headers=h,
                    json={"segment": "A", "kind": "exit", "seq": 4})
    assert r.status_code == 200
    a = seg_state(r.json()["state"], "A")
    assert a["integrity"] == "gap" and a["occupancy_state"] == "unknown"

    # 补传 #3 -> 序号连续、结存为 0
    r = client.post(f"{BASE}/sim/vehicle-event", headers=h,
                    json={"segment": "A", "kind": "exit", "seq": 3,
                          "vehicle_ref": "云A·1001"})
    assert r.status_code == 200
    a = seg_state(r.json()["state"], "A")
    assert a["integrity"] == "ok" and a["occupancy_state"] == "empty_detected"


def test_count_imbalance_requires_manual_review(client, auth):
    h = auth("field")
    oid, _ = reset_ds(client, h)
    r = client.post(f"{BASE}/sim/count-flag", headers=h,
                    json={"segment": "B", "imbalance": True})
    assert r.status_code == 200
    b = seg_state(r.json()["state"], "B")
    assert b["integrity"] == "imbalance" and b["occupancy_state"] == "unknown"

    r = client.post(f"{BASE}/orders/{oid}/segments/B/reconcile", headers=h,
                    json={"actual_count": 0, "note": "核对轴数与录像，确认为 0"})
    assert r.status_code == 200
    assert seg_state(r.json()["state"], "B")["occupancy_state"] == "empty_detected"


def test_stale_phase_vehicle_event_does_not_change_occupancy(client, auth):
    h = auth("field")
    oid, st = reset_ds(client, h)
    assert seg_state(st, "A")["inside_count"] == 2

    # 取消使 phase 1 -> 2
    client.post(f"{BASE}/orders/{oid}/cancel", headers=h, json={"reason": "x"})

    # 伪造一条“第 1 阶段晚到的入车事件”
    r = client.post(f"{BASE}/sim/vehicle-event", headers=h,
                    json={"segment": "A", "kind": "entry", "phase": 1,
                          "vehicle_ref": "GHOST-OLD"})
    assert r.status_code == 200
    assert r.json()["disposition"] == "stale_phase"

    st = ds_state(client)
    a = seg_state(st, "A")
    # 仍为初始 2 辆，旧阶段事件不进入当前占用
    assert a["inside_count"] == 2
    assert any(e["disposition"] == "stale_phase" for e in st["events"])
