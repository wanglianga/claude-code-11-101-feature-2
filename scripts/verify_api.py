#!/usr/bin/env python3
"""对运行中的平台执行题目五场景核验（仅用标准库）。

用法：
  python scripts/verify_api.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8010

脚本会先用调度员账号重置演示数据，再完整走查：
  几何算例 / 第三车道并行与冲突拦截 / 撤销+旧回执 stale /
  入口确认缺失挡开工 / A 先撤 B 未退的共享引用阻塞 /
  联合通车 / 重复回执幂等 / 百米外包 K1+820 入口差异。
"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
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


def req(method, path, token=None, body=None):
    url = BASE + path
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


def login(u):
    st, d = req("POST", "/api/auth/login", body={"username": u, "password": "test1234"})
    assert st == 200, (u, st, d)
    return d["token"]


def board(tok):
    st, d = req("GET", "/api/board", tok)
    assert st == 200
    return d


def by_code(b, code):
    return next(p for p in b["permits"] if p["code"] == code)


def set_manual(tok_field, pid, b):
    p = next(x for x in b["permits"] if x["id"] == pid)
    for it in p["items"]:
        if it.get("device"):
            req("PUT", f"/api/simulator/devices/{it['device']['id']}/config", tok_field,
                {"sim_mode": "manual", "sim_delay_seconds": 0})


def confirm_all(tok_field, pid, b, exclude_entrance=None):
    p = next(x for x in b["permits"] if x["id"] == pid)
    for it in p["items"]:
        ent_code = (it.get("entrance") or {}).get("code")
        if exclude_entrance and ent_code == exclude_entrance:
            continue
        st, d = req("POST", f"/api/items/{it['id']}/confirm", tok_field,
                    {"note": "验证脚本逐项确认"})
        assert st == 200, (it["id"], st, d)


def clear_crew(tok_crew, p, b):
    p = next(x for x in b["permits"] if x["id"] == p["id"])
    sid = p["session"]["id"]
    req("POST", f"/api/crew/sessions/{sid}/check-out-all", tok_crew, {})
    for e in p["session"]["equipment"]:
        req("POST", f"/api/crew/equipment/{e['id']}/remove", tok_crew, {"removed": True})


def main():
    wait_health()
    td = login("dispatcher")
    tf = login("field")
    tc = login("crew")
    tc3 = login("crew3")
    tr = login("reviewer")

    print("== 0. 重置为初始演示数据 ==")
    st, _ = req("POST", "/api/admin/reset-demo", td)
    check("重置演示数据成功", st == 200, f"status={st}")
    time.sleep(0.4)
    b = board(td)

    print("== 1. 几何算例与控制组织方式 ==")
    ex = b["geometry_example"]
    check("精确分段联合长度=1200m", ex["precise_union_length"] == 1200)
    check("百米外包联合长度=1300m", ex["unit100_union_length"] == 1300)
    check("K1+820 精确策略不纳入", ex["entrance_1820"]["precise_included"] is False)
    check("K1+820 外包策略必须纳入", ex["entrance_1820"]["unit100_included"] is True)

    A, B, C, D = by_code(b, "YG-2026-001"), by_code(b, "YG-2026-002"), \
                 by_code(b, "YG-2026-003"), by_code(b, "YG-2026-004")
    check("种子含两份题例申请 A/B", bool(A and B))

    print("== 2. 第三车道并行任务 C 已在施工 ==")
    check("C 为第三车道且施工中", C["lane_no"] == 3 and C["status"] == "active")
    cz = next((z for z in b["zones"] if z["start_m"] == 3650 and z["end_m"] == 4350), None)
    check("C 实际封闭区段 K3+650–K4+350 生效", bool(cz and cz["actually_controlled"]))

    print("== 3. 批准 A/B；重叠的第三车道 D 被拦截 ==")
    for p in (A, B):
        st, d = req("POST", f"/api/permits/{p['id']}/approve", td, {"strategy": "precise"})
        check(f"批准 {p['code']}", st == 200, str(d))
    st, d = req("POST", f"/api/permits/{D['id']}/approve", td, {})
    detail = d.get("detail", {})
    check("D 与 A 同位置重叠被 409 拦截", st == 409 and bool(detail.get("conflicts")))

    b = board(td)
    set_manual(tf, A["id"], b)
    set_manual(tf, B["id"], b)

    print("== 4. 模拟器拒绝->重做->成功 ==")
    b = board(td)
    item = next(i for i in by_code(b, A["code"])["items"] if i["category"] == "warning")
    st, d = req("POST", f"/api/items/{item['id']}/dispatch", tf)
    cid = d.get("command_id")
    st, d = req("POST", f"/api/simulator/commands/{cid}/respond", tf, {"result": "rejected"})
    check("模拟拒绝回执成功入库", st == 200)
    b = board(td)
    item2 = next(i for i in by_code(b, A["code"])["items"] if i["id"] == item["id"])
    check("条目变为 failed", item2["status"] == "failed")
    st, d = req("POST", f"/api/items/{item['id']}/dispatch", tf)
    cid2 = d["command_id"]
    st, d = req("POST", f"/api/simulator/commands/{cid2}/respond", tf, {"result": "confirmed"})
    check("重新下发并确认成功", d.get("disposition") == "applied")

    print("== 5. 入口确认未到 -> 禁止开工 ==")
    b = board(td)
    confirm_all(tf, A["id"], b, exclude_entrance="E04")
    st, d = req("POST", f"/api/crew/permits/{A['id']}/check-in", tc, {})
    miss = d.get("detail", {}).get("missing_controls", [])
    check("签到被 409 拒绝", st == 409)
    check("缺失项包含入口告知", any(m["category"] == "entrance_notice" for m in miss))
    b = board(td)
    ent = next(i for i in by_code(b, A["code"])["items"]
               if i.get("entrance") and i["entrance"]["code"] == "E04")
    req("POST", f"/api/items/{ent['id']}/confirm", tf, {"note": "入口已管控"})
    codes = {i["entrance"]["code"] for i in by_code(board(td), A["code"])["items"] if i.get("entrance")}
    check("精确策略下 A 含 E03/E04 但不含 K1+820 的 E02", {"E03", "E04"} <= codes and "E02" not in codes)
    st, _ = req("POST", f"/api/crew/permits/{A['id']}/check-in", tc, {})
    check("补齐确认后 A 签到开工", st == 200)

    b = board(td)
    confirm_all(tf, B["id"], b)
    st, _ = req("POST", f"/api/crew/permits/{B['id']}/check-in", tc, {})
    check("B 签到开工", st == 200)

    print("== 6. 实际封闭范围与共享引用 ==")
    zm = {(z["start_m"], z["end_m"]): z for z in board(td)["zones"]}
    check("原子区段 1850-2450 / 2450-2550 / 2550-3050 齐全",
          all(k in zm for k in [(1850, 2450), (2450, 2550), (2550, 3050)]))
    sh = zm.get((2450, 2550))
    check("共享段 K2+450–K2+550 引用数=2 且实际生效",
          bool(sh and sh["ref_count"] == 2 and sh["shared"] and sh["actually_controlled"]))
    ab_len = sum(zm[k]["length_m"] for k in [(1850, 2450), (2450, 2550), (2550, 3050)])
    check("A+B 实际封闭联合长度=1200m", ab_len == 1200)

    print("== 7. 许可临时撤销 / 重新核发 / 旧回执 stale ==")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    later = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 8 * 3600))
    st, d = req("POST", "/api/permits", td, {
        "title": "验证脚本撤销推演 E", "lane_no": 2,
        "work_start_m": 4700, "work_end_m": 5000,
        "work_start_at": now, "work_end_at": later,
        "strategy": "precise", "team_id": 1})
    E = d["id"]
    req("POST", f"/api/permits/{E}/approve", td, {})
    req("POST", f"/api/permits/{E}/revoke", td, {"reason": "临时撤销核验"})
    st, _ = req("POST", f"/api/crew/permits/{E}/check-in", tc, {})
    check("撤销状态下禁止开工", st == 409)
    st, d = req("POST", "/api/simulator/inject", tf,
                {"permit_id": E, "revision_no": 1, "action": "remove", "result": "confirmed"})
    check("撤销后旧 R1 回执判 stale", d.get("disposition") == "stale")
    st, d = req("POST", f"/api/permits/{E}/reissue", td, {"note": "重新核发"})
    check("重新核发为 R2", st == 200 and d.get("current_revision") == 2)
    st, d = req("POST", "/api/simulator/inject", tf,
                {"permit_id": E, "revision_no": 1, "action": "remove", "result": "confirmed"})
    check("晚到的 R1 旧解除回执仍判 stale", d.get("disposition") == "stale")
    b = board(td)
    set_manual(tf, E, b)
    check("R2 未确认前不能开工",
          req("POST", f"/api/crew/permits/{E}/check-in", tc, {})[0] == 409)
    confirm_all(tf, E, board(td))
    check("R2 全部确认后可开工",
          req("POST", f"/api/crew/permits/{E}/check-in", tc, {})[0] == 200)

    print("== 8. A 先撤、B 未退：人员/设备/共享引用三重阻塞 ==")
    A = by_code(board(td), A["code"])
    st, d = req("POST", f"/api/crew/permits/{A['id']}/withdraw", tc)
    det = d.get("detail", {})
    check("未清点时撤场被拒（6 人 + 5 设备）",
          st == 409 and len(det.get("people_on_site", [])) == 6
          and len(det.get("equipment_on_site", [])) == 5)
    req("POST", f"/api/crew/sessions/{A['session']['id']}/check-out-all", tc, {})
    st, d = req("POST", f"/api/crew/permits/{A['id']}/withdraw", tc)
    check("人已清但设备未撤仍被拒",
          st == 409 and len(d["detail"].get("equipment_on_site", [])) == 5)
    clear_crew(tc, A, board(td))
    st, _ = req("POST", f"/api/crew/permits/{A['id']}/withdraw", tc)
    check("人清设备撤后 A 撤场成功", st == 200)

    pre = req("GET", f"/api/review/permits/{A['id']}/precheck", tr)[1]
    codes = {g["code"] for g in pre.get("group", [])}
    check("通车核查识别 A+B 联合组", {"YG-2026-001", "YG-2026-002"} <= codes)
    check("B 未退时 can_open=false", pre.get("can_open") is False)
    check("列出共享段 2450-2550",
          any(z["start_m"] == 2450 and z["end_m"] == 2550 for z in pre.get("shared_zones", [])))
    st, _ = req("POST", f"/api/review/permits/{A['id']}/opening", tr, {})
    check("共享引用未解除，不生成通车确认", st == 409)
    zm = {(z["start_m"], z["end_m"]): z for z in board(td)["zones"]}
    check("A 撤后共享段仍 active 且引用数=2",
          zm[(2450, 2550)]["status"] == "active" and zm[(2450, 2550)]["ref_count"] == 2)

    print("== 9. B 撤场后复核员签发联合通车 ==")
    B = by_code(board(td), B["code"])
    clear_crew(tc, B, board(td))
    st, _ = req("POST", f"/api/crew/permits/{B['id']}/withdraw", tc)
    check("B 撤场成功", st == 200)
    pre = req("GET", f"/api/review/permits/{A['id']}/precheck", tr)[1]
    check("联合组条件满足 can_open=true", pre.get("can_open") is True)
    st, _ = req("POST", f"/api/review/permits/{A['id']}/opening", td, {})
    check("调度员不能做复核通车（职责分离 403）", st == 403)
    st, d = req("POST", f"/api/review/permits/{A['id']}/opening", tr,
                {"note": "验证：回执齐全，同意联合通车"})
    check("复核员签发联合通车确认", st == 200 and bool(d.get("opening_code")))

    b = board(td)
    check("A/B 均为 opened",
          by_code(b, "YG-2026-001")["status"] == "opened"
          and by_code(b, "YG-2026-002")["status"] == "opened")
    op = by_code(b, "YG-2026-001")["opening"]
    check("一张确认关联 A+B", set(op["permit_codes"]) == {"YG-2026-001", "YG-2026-002"})
    zm = {(z["start_m"], z["end_m"]): z for z in b["zones"]}
    check("A/B 三个原子区段均 released",
          all(zm[k]["status"] == "released" for k in [(1850, 2450), (2450, 2550), (2550, 3050)]))
    cz2 = next(z for z in b["zones"] if z["start_m"] == 3650)
    check("C 的第三车道封闭不受影响", cz2["status"] == "active" and cz2["actually_controlled"])

    print("== 10. 旧解除回执晚到 / 重复回执幂等 ==")
    cmd = next(c for c in b["commands"] if c["action"] == "remove" and c["permit_id"] == A["id"])
    st, d1 = req("POST", f"/api/simulator/commands/{cmd['id']}/respond", tf, {"result": "confirmed"})
    check("晚到解除回执可处理但不改变通车结论", st == 200)
    rcpts = req("GET", "/api/board", td)[1]["receipts"]
    rid = next(r["id"] for r in rcpts if r["receipt_no"] == d1["receipt_no"])
    st, d2 = req("POST", f"/api/simulator/receipts/{rid}/retransmit", tf)
    check("同一回执重传判 duplicate", d2.get("disposition") == "duplicate")
    st, d3 = req("POST", "/api/simulator/inject", tr,
                 {"permit_id": A["id"], "revision_no": 99, "action": "remove", "result": "confirmed"})
    check("幽灵修订号回执判 stale", d3.get("disposition") == "stale")
    check("A 始终保持 opened，未被旧回执重开", by_code(board(td), "YG-2026-001")["status"] == "opened")

    print("== 11. 百米外包接口级核对 K1+820 ==")
    st, d = req("POST", "/api/permits", td, {
        "code": "YG-2026-U100", "title": "外包核对 F", "lane_no": 1,
        "work_start_m": 2000, "work_end_m": 2400,
        "work_start_at": now, "work_end_at": later,
        "strategy": "unit100", "team_id": 1})
    fid = d["id"]
    req("POST", f"/api/permits/{fid}/approve", td, {})
    f = next(p for p in board(td)["permits"] if p["id"] == fid)
    check("F 外包控制范围=1800–2600", f["revisions"][-1]["control_range"] == [1800, 2600])
    codes = {i["entrance"]["code"] for i in f["items"] if i.get("entrance")}
    check("K1+820 的 E02 进入实际封闭入口告知清单", "E02" in codes)

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
