#!/usr/bin/env python3
"""方向切换办理（A/B 可隔离段）端到端核验，仅用标准库。

用法：
  python scripts/verify_direction_switch.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8000

覆盖题面要求：
  初始算例(A=2/B=0/门已关) · 整条第6分钟 · 分段第1分钟B支路/第6分钟全线 ·
  B先反向后A清空被推翻+旧阶段回执stale · 段间门关闭失败与整条兜底 ·
  切换后取消(现场不回滚/历史不抹除/晚到开门回执stale) ·
  两人同时相反方向命令(乐观锁,仅一个成功) · 缺号/断联保持未知不超时归零。

前置：后端已启动（README 第 2 节），并可用 field/test1234 登录。
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
API = BASE + "/api/direction-switch"
PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  \033[32m✓\033[0m {name}")
    else:
        FAIL += 1
        print(f"  \033[31m✗ {name} {detail}\033[0m")


def req(method, path, token=None, body=None, base=API):
    url = base + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def login(username):
    st, data = req("POST", "/api/auth/login",
                   body={"username": username, "password": "test1234"},
                   base=BASE)
    assert st == 200, (st, data)
    return data["token"]


class Ctx:
    def __init__(self, token):
        self.t = token

    def reset(self, gate="closed"):
        st, d = req("POST", "/sim/reset", self.t, {"gate_state": gate})
        assert st == 200, (st, d)
        return d["state"]

    def post(self, path, body=None, ok=True):
        st, d = req("POST", path, self.t, body if body is not None else {})
        if ok:
            assert st == 200, (path, st, d)
            return d
        return st, d

    def put(self, path, body):
        st, d = req("PUT", path, self.t, body)
        assert st == 200, (path, st, d)
        return d

    def state(self):
        st, d = req("GET", "/state", self.t)
        assert st == 200
        return d

    # 高层封装（全部带当前 version）
    def oid(self, s):
        return s["order"]["id"]

    def strategy(self, s, name):
        return self.post(f"/orders/{self.oid(s)}/strategy",
                         {"strategy": name, "expected_version": s["order"]["version"]})["state"]

    def close_ents(self, s):
        return self.post(f"/orders/{self.oid(s)}/close-entrances",
                         {"expected_version": s["order"]["version"]})["state"]

    def confirm_clear(self, s, seg):
        return self.post(f"/orders/{self.oid(s)}/segments/{seg}/confirm-clear",
                         {"note": "核验脚本", "expected_version": s["order"]["version"]})["state"]

    def switch_sign(self, s, seg):
        return self.post(f"/orders/{self.oid(s)}/segments/{seg}/switch-sign",
                         {"expected_version": s["order"]["version"]})["state"]

    def switch_whole(self, s):
        return self.post(f"/orders/{self.oid(s)}/switch-whole-sign",
                         {"expected_version": s["order"]["version"]})["state"]

    def advance(self, minutes):
        d = self.post("/sim/advance", {"minutes": minutes})
        return d["state"], d["summary"]

    def act(self, s, code, action, ok=True):
        return self.post(f"/orders/{self.oid(s)}/devices/{code}/act",
                         {"action": action, "expected_version": s["order"]["version"]}, ok=ok)

    def reopen(self, s):
        return self.post(f"/orders/{self.oid(s)}/reopen-entrances",
                         {"expected_version": s["order"]["version"]})["state"]

    def recheck(self, s):
        return self.post(f"/orders/{self.oid(s)}/recheck",
                         {"expected_version": s["order"]["version"]})["state"]


def seg(s, code):
    return next(x for x in s["segments"] if x["code"] == code)


def dev(s, code):
    return next(x for x in s["devices"] if x["code"] == code)


def wait_health():
    for _ in range(40):
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    print("服务未就绪：" + BASE)
    sys.exit(2)


def main():
    wait_health()
    c = Ctx(login("field"))

    print("== 0. 题面初始算例 ==")
    s = c.reset()
    check("初始 A=2 辆且 occupied", seg(s, "A")["inside_count"] == 2
          and seg(s, "A")["occupancy_state"] == "occupied")
    check("初始 B 已空", seg(s, "B")["inside_count"] == 0
          and seg(s, "B")["occupancy_state"] == "empty_detected")
    check("段间门已确认关闭", dev(s, "GATE_AB")["confirmed_state"] == "closed")
    check("两端入口开启", dev(s, "ENT_A")["confirmed_state"] == "open"
          and dev(s, "ENT_B")["confirmed_state"] == "open")
    check("A/B 标志均为原方向 west", seg(s, "A")["field_direction"] == "west"
          and seg(s, "B")["field_direction"] == "west")
    check("下一步=选择边界方案", s["next_action"]["key"] == "choose_strategy")

    print("== 1. 整条方案：第 6 分钟恢复 ==")
    s = c.reset()
    s = c.strategy(s, "whole")
    s = c.close_ents(s)
    check("两端入口实际关闭", dev(s, "ENT_A")["confirmed_state"] == "closed"
          and dev(s, "ENT_B")["confirmed_state"] == "closed")
    s, summ = c.advance(5)
    check("第5分钟 A 两车全部驶离",
          {x["vehicle_ref"] for x in summ["exited"]} == {"云A·1001", "云A·1002"}
          and s["order"]["clock_min"] == 5)
    s = c.confirm_clear(s, "A")
    s = c.confirm_clear(s, "B")
    c.switch_whole(s)
    s, _ = c.advance(1)
    check("第6分钟 A/B 标志均确认 east",
          seg(s, "A")["field_direction"] == "east"
          and seg(s, "B")["field_direction"] == "east"
          and s["order"]["clock_min"] == 6)
    s = c.reopen(s)
    check("整条方案第6分钟完成", s["order"]["status"] == "completed"
          and s["order"]["completed_at_min"] == 6)
    check("整条方案不提前开放 B 支路", s["order"]["branch_service_at_min"] is None)

    print("== 2. 分段方案：第1分钟 B 支路，第6分钟全线 ==")
    s = c.reset()
    s = c.strategy(s, "segmented")
    s = c.close_ents(s)
    s = c.confirm_clear(s, "B")
    s = c.switch_sign(s, "B")
    s, _ = c.advance(1)
    check("第1分钟 B 已反向", seg(s, "B")["field_direction"] == "east"
          and s["order"]["clock_min"] == 1)
    s = c.act(s, "BR_B", "open")["state"]
    check("第1分钟开放 B 独立支路", s["order"]["branch_service_at_min"] == 1)
    st, d = c.act(s, "GATE_AB", "open", ok=False)
    check("A 仍原方向时开段间门被互锁拦截(409)", st == 409
          and d["detail"]["code"] in ("opposite_directions_gate_blocked", "recheck_required"))
    s, _ = c.advance(4)
    s = c.confirm_clear(s, "A")
    s = c.switch_sign(s, "A")
    s, _ = c.advance(1)
    check("第6分钟 A 也反向", seg(s, "A")["field_direction"] == "east"
          and s["order"]["clock_min"] == 6)
    s = c.recheck(s)
    check("联通前方向核对通过", s["order"]["connection_rechecked"] is True)
    s = c.act(s, "GATE_AB", "open")["state"]
    check("第6分钟全线联通", s["order"]["full_connected_at_min"] == 6)
    s = c.reopen(s)
    check("分段方案第6分钟完成", s["order"]["status"] == "completed"
          and s["order"]["completed_at_min"] == 6
          and s["order"]["branch_service_at_min"] == 1)

    print("== 3. B 先反向后 A 清空被推翻 + 旧阶段标志回执 stale ==")
    s = c.reset()
    s = c.strategy(s, "segmented")
    s = c.close_ents(s)
    s = c.confirm_clear(s, "B")
    s = c.switch_sign(s, "B")
    s, _ = c.advance(1)
    s = c.act(s, "BR_B", "open")["state"]
    s, _ = c.advance(4)
    s = c.confirm_clear(s, "A")
    phase = s["order"]["phase"]
    s = c.switch_sign(s, "A")
    pending = next(x for x in s["commands"]
                   if x["action"] == "switch_sign" and x["status"] == "pending")
    _, d = req("POST", "/sim/vehicle-event", c.t,
               {"segment": "A", "kind": "entry", "vehicle_ref": "云A·9999"})
    s = d["state"]
    check("新入车推翻 A 清空确认", seg(s, "A")["clear_status"] == "overturned"
          and seg(s, "A")["inside_count"] == 1)
    check("推翻推进 phase 栅栏", s["order"]["phase"] == phase + 1)
    check("B 已反向与支路服务不受影响", seg(s, "B")["field_direction"] == "east"
          and s["order"]["branch_service_at_min"] == 1)
    st, d = req("POST", f"/commands/{pending['id']}/respond", c.t,
                {"result": "confirmed"})
    check("旧阶段 A 标志回执判 stale_phase", st == 200
          and d["disposition"] == "stale_phase")
    s = c.state()
    check("A 现场方向未被旧回执改变", seg(s, "A")["field_direction"] == "west")
    _, d = req("POST", "/sim/drain", c.t, {"segment": "A", "count": 1})
    s = d["state"]
    check("继续清空后 A 重新为空", seg(s, "A")["occupancy_state"] == "empty_detected")
    s = c.confirm_clear(s, "A")
    s = c.switch_sign(s, "A")
    s, _ = c.advance(1)
    check("恢复后 A 可重新反向", seg(s, "A")["field_direction"] == "east")

    print("== 4. 段间门关闭失败 -> 阻塞分段，可整条兜底 ==")
    s = c.reset(gate="open")
    oid = c.oid(s)
    c.put(f"/orders/{oid}/devices/GATE_AB/sim-config", {"sim_mode": "auto_reject"})
    s = c.strategy(s, "segmented")
    d = c.act(s, "GATE_AB", "close")
    s = d["state"]
    check("关门被模拟设备拒绝 -> fault", dev(s, "GATE_AB")["state"] == "fault")
    check("出现 gate_close_failed 阻塞与恢复项",
          any(b["code"] == "gate_close_failed" for b in s["blockers"])
          and s["next_action"]["key"] == "retry_gate")
    s = c.close_ents(s)
    s = c.confirm_clear(s, "B")
    st, d = req("POST", f"/orders/{oid}/segments/B/switch-sign", c.t, {})
    check("门未关时分段切 B 标志被 409 拦截", st == 409
          and any(m["code"] == "gate_not_closed" for m in d["detail"]["missing"]))
    s = c.strategy(s, "whole")
    s, _ = c.advance(5)
    s = c.confirm_clear(s, "A")
    s = c.confirm_clear(s, "B")
    c.switch_whole(s)
    s, _ = c.advance(1)
    s = c.reopen(s)
    check("回退整条方案仍在第6分钟完成", s["order"]["status"] == "completed"
          and s["order"]["completed_at_min"] == 6)

    print("== 5. 切换后取消：现场不回滚 / 晚到开门回执 stale / 历史保留 ==")
    s = c.reset()
    s = c.strategy(s, "segmented")
    s = c.close_ents(s)
    s = c.confirm_clear(s, "B")
    s = c.switch_sign(s, "B")
    s, _ = c.advance(1)
    s = c.act(s, "BR_B", "open")["state"]
    s, _ = c.advance(4)
    s = c.confirm_clear(s, "A")
    s = c.switch_sign(s, "A")
    s, _ = c.advance(1)
    s = c.recheck(s)
    oid = c.oid(s)
    c.put(f"/orders/{oid}/devices/GATE_AB/sim-config", {"sim_mode": "manual"})
    s = c.act(s, "GATE_AB", "open")["state"]
    gate_cmd = next(x for x in s["commands"]
                    if x["device_code"] == "GATE_AB" and x["status"] == "pending")
    events_before = len(s["events"])
    st, d = req("POST", f"/orders/{oid}/cancel", c.t,
                {"reason": "核验：操作员取消", "expected_version": s["order"]["version"]})
    check("取消成功 -> canceled_hold", st == 200
          and d["state"]["order"]["status"] == "canceled_hold")
    s = d["state"]
    check("取消后现场方向不回滚(east/east)",
          seg(s, "A")["field_direction"] == "east"
          and seg(s, "B")["field_direction"] == "east")
    st, d = req("POST", f"/commands/{gate_cmd['id']}/respond", c.t,
                {"result": "confirmed", "note": "很晚的开门回执"})
    check("晚到开门回执判 stale_phase", d["disposition"] == "stale_phase")
    s = c.state()
    check("stale 开门回执未把门打开", dev(s, "GATE_AB")["confirmed_state"] == "closed")
    check("车辆历史事件未被抹除", len(s["events"]) >= events_before)
    st, d = req("POST", f"/orders/{oid}/manual-close", c.t,
                {"note": "转人工导流", "expected_version": s["order"]["version"]})
    check("可人工复核终结", st == 200 and d["state"]["order"]["status"] == "closed_manual")
    check("终结后历史仍在", len(c.state()["events"]) >= events_before)

    print("== 6. 两人同时发相反方向命令（乐观锁，仅一个成功）==")
    s = c.reset()
    oid = c.oid(s)
    barrier = threading.Barrier(2)
    results = []

    def concurrent(target):
        token = login("dispatcher")
        barrier.wait()
        code, data = req("POST", f"/orders/{oid}/request-direction", token,
                         {"target_direction": target, "expected_version": 1})
        results.append((target, code,
                        data.get("detail", {}).get("code") if isinstance(data.get("detail"), dict) else None))

    ts = [threading.Thread(target=concurrent, args=("east",)),
          threading.Thread(target=concurrent, args=("west",))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    ok = [r for r in results if r[1] == 200]
    conflict = [r for r in results if r[1] == 409 and r[2] == "version_conflict"]
    check("并发相反命令恰好一个 200", len(ok) == 1, str(results))
    check("另一个 409 version_conflict", len(conflict) == 1, str(results))
    s = c.state()
    check("最终方向为胜者方向且版本=2",
          s["order"]["version"] == 2
          and s["order"]["requested_direction"] == ok[0][0])

    print("== 7. 缺号 / 断联：该段未知，推进时间不自动归零 ==")
    s = c.reset()
    _, d = req("POST", "/sim/feed", c.t, {"segment": "A", "state": "offline"})
    check("断联 -> A unknown", seg(d["state"], "A")["occupancy_state"] == "unknown"
          and seg(d["state"], "A")["inside_count"] is None)
    s, _ = c.advance(30)
    check("推进30分钟仍 unknown（不超时归零）",
          seg(s, "A")["occupancy_state"] == "unknown"
          and seg(s, "A")["inside_count"] is None)
    s = c.reset()
    _, d = req("POST", "/sim/vehicle-event", c.t,
               {"segment": "A", "kind": "exit", "seq": 4})
    check("注入跳号 #4 -> gap/unknown",
          seg(d["state"], "A")["integrity"] == "gap"
          and seg(d["state"], "A")["occupancy_state"] == "unknown")
    _, d = req("POST", "/sim/vehicle-event", c.t,
               {"segment": "A", "kind": "exit", "seq": 3, "vehicle_ref": "云A·1001"})
    check("补传 #3 后恢复 ok/empty",
          seg(d["state"], "A")["integrity"] == "ok"
          and seg(d["state"], "A")["occupancy_state"] == "empty_detected")

    print(f"\n方向切换核验结果：{PASS} 通过，{FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
