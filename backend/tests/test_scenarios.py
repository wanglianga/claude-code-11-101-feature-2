"""端到端验证题目要求的全部关键场景：

1. 第三车道同时被另一任务封闭（C），且重叠作业申请被“同一位置最多一条”拦截；
2. 许可临时撤销 -> 禁止开工，重新核发新修订，旧修订回执 stale；
3. A 先撤、B 未退 -> A 不能生成恢复通车确认，共享段引用计数=2；
4. 入口确认未到 -> 签到开工被拒绝并列出缺失入口告知项；
5. 旧解除回执晚到 / 重复回执 -> stale / duplicate，绝不重开旧许可；
另含百米外包模式下 K1+820 入口必须入清单的接口级核对。
"""
import time
from datetime import datetime, timedelta

from app.models import Receipt
from sqlalchemy import select


def board(client):
    r = client.get("/api/board")
    assert r.status_code == 200
    return r.json()


def permit_by_code(b, code):
    return next(p for p in b["permits"] if p["code"] == code)


def set_devices_manual(client, h, permit_id):
    b = board(client)
    p = next(x for x in b["permits"] if x["id"] == permit_id)
    for item in p["items"]:
        if item["device"]:
            r = client.put(
                f"/api/simulator/devices/{item['device']['id']}/config",
                headers=h,
                json={"sim_mode": "manual", "sim_delay_seconds": 0},
            )
            assert r.status_code == 200, r.text


def confirm_all_items(client, h_field, permit_id, exclude_categories=(), exclude_entrance=None):
    b = board(client)
    p = next(x for x in b["permits"] if x["id"] == permit_id)
    done = []
    for item in p["items"]:
        if item["category"] in exclude_categories:
            continue
        if exclude_entrance and item.get("entrance") and item["entrance"]["code"] == exclude_entrance:
            continue
        r = client.post(f"/api/items/{item['id']}/confirm", headers=h_field, json={"note": "逐项核对无误"})
        assert r.status_code == 200, r.text
        done.append(item["id"])
    return done


def checkout_and_clear_equipment(client, h_crew, permit):
    s = permit["session"]
    r = client.post(f"/api/crew/sessions/{s['id']}/check-out-all", headers=h_crew, json={})
    assert r.status_code == 200, r.text
    for e in s["equipment"]:
        r = client.post(f"/api/crew/equipment/{e['id']}/remove", headers=h_crew, json={"removed": True})
        assert r.status_code == 200, r.text


def test_board_geometry_example_numbers(client, auth):
    b = board(client)
    ex = b["geometry_example"]
    assert ex["precise_union_length"] == 1200
    assert ex["unit100_union_length"] == 1300
    assert ex["entrance_1820"]["precise_included"] is False
    assert ex["entrance_1820"]["unit100_included"] is True


def test_full_verification_scenarios(client, db, auth):
    h_disp = auth("dispatcher")
    h_field = auth("field")
    h_crew = auth("crew")
    h_crew3 = auth("crew3")
    h_rev = auth("reviewer")

    b = board(client)
    A = permit_by_code(b, "YG-2026-001")
    B = permit_by_code(b, "YG-2026-002")
    C = permit_by_code(b, "YG-2026-003")
    D = permit_by_code(b, "YG-2026-004")

    # ------------------------------------------------------------ 批准 A/B
    for p in (A, B):
        r = client.post(f"/api/permits/{p['id']}/approve", headers=h_disp, json={"strategy": "precise"})
        assert r.status_code == 200, r.text
        assert r.json()["current_revision"] == 1

    # ----------------- 场景 1（冲突面）：第三车道 D 与 A 同位置重叠 -> 拦截
    r = client.post(f"/api/permits/{D['id']}/approve", headers=h_disp, json={})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["conflicts"][0]["code"] == "YG-2026-001"
    assert "同一位置最多封闭一条" in detail["message"]

    # 非调度员不能批准
    assert client.post(f"/api/permits/{A['id']}/approve", headers=h_field, json={}).status_code == 403

    set_devices_manual(client, h_field, A["id"])
    set_devices_manual(client, h_field, B["id"])

    # ----------------- 模拟器：拒绝 -> 条目 failed -> 重发 -> 成功
    b = board(client)
    A = permit_by_code(b, A["code"])
    warn_item = next(i for i in A["items"] if i["category"] == "warning")
    r = client.post(f"/api/items/{warn_item['id']}/dispatch", headers=h_field)
    assert r.status_code == 200, r.text
    cmd_id = r.json()["command_id"]
    r = client.post(
        f"/api/simulator/commands/{cmd_id}/respond",
        headers=h_field,
        json={"result": "rejected"},
    )
    assert r.status_code == 200
    b = board(client)
    warn_item = next(i for i in permit_by_code(b, A["code"])["items"] if i["id"] == warn_item["id"])
    assert warn_item["status"] == "failed"

    r = client.post(f"/api/items/{warn_item['id']}/dispatch", headers=h_field)
    cmd_id2 = r.json()["command_id"]
    r = client.post(
        f"/api/simulator/commands/{cmd_id2}/respond",
        headers=h_field,
        json={"result": "confirmed"},
    )
    assert r.json()["disposition"] == "applied"

    # ----------------- 模拟器延迟回执（0.3s）后条目才确认
    iso_item = next(i for i in permit_by_code(board(client), A["code"])["items"] if i["category"] == "isolation")
    r = client.post(f"/api/items/{iso_item['id']}/dispatch", headers=h_field)
    cmd_delay = r.json()["command_id"]
    r = client.post(
        f"/api/simulator/commands/{cmd_delay}/respond",
        headers=h_field,
        json={"result": "confirmed", "delay_seconds": 0.3},
    )
    assert r.json().get("scheduled") is True
    time.sleep(0.7)
    iso_item = next(i for i in permit_by_code(board(client), A["code"])["items"] if i["id"] == iso_item["id"])
    assert iso_item["status"] == "confirmed"

    # --------- 场景 4：入口确认未到（留 E04 大桥匝道入口）-> 禁止开工
    confirm_all_items(client, h_field, A["id"], exclude_entrance="E04")
    r = client.post(f"/api/crew/permits/{A['id']}/check-in", headers=h_crew, json={})
    assert r.status_code == 409
    missing = r.json()["detail"]["missing_controls"]
    assert any(m["category"] == "entrance_notice" for m in missing)
    assert any("大桥匝道" in m["name"] for m in missing)

    # 补上入口确认后开工
    b = board(client)
    ent_item = next(
        i for i in permit_by_code(b, A["code"])["items"]
        if i.get("entrance") and i["entrance"]["code"] == "E04"
    )
    r = client.post(f"/api/items/{ent_item['id']}/confirm", headers=h_field, json={"note": "入口已管控并告知"})
    assert r.status_code == 200

    # A 的入口清单必须含 E03/E04，但不能含 1820 的 E02（精确策略）
    a_items = permit_by_code(board(client), A["code"])["items"]
    ent_codes = {i["entrance"]["code"] for i in a_items if i.get("entrance")}
    assert {"E03", "E04"} <= ent_codes
    assert "E02" not in ent_codes

    assert client.post(f"/api/crew/permits/{A['id']}/check-in", headers=h_crew, json={}).status_code == 200

    # B：演示一次“回执重传 -> duplicate 幂等”，其余全部确认后开工
    b = board(client)
    B = permit_by_code(b, B["code"])
    bitem = B["items"][0]
    r = client.post(f"/api/items/{bitem['id']}/dispatch", headers=h_field)
    bcmd = r.json()["command_id"]
    r = client.post(f"/api/simulator/commands/{bcmd}/respond", headers=h_field, json={"result": "confirmed"})
    rcpt_no = r.json()["receipt_no"]
    rcpt = db.scalar(select(Receipt).where(Receipt.receipt_no == rcpt_no))
    assert rcpt is not None
    r = client.post(f"/api/simulator/receipts/{rcpt.id}/retransmit", headers=h_field)
    assert r.status_code == 200
    assert r.json()["disposition"] == "duplicate"
    db.expire_all()
    assert len(db.scalars(select(Receipt).where(Receipt.receipt_no == rcpt_no)).all()) == 1

    confirm_all_items(client, h_field, B["id"])
    assert client.post(f"/api/crew/permits/{B['id']}/check-in", headers=h_crew, json={}).status_code == 200

    # ----------------- 场景 1（并行面）：第三车道 C 同时被封闭
    r = client.post(f"/api/permits/{C['id']}/approve", headers=h_disp, json={})
    assert r.status_code == 200
    set_devices_manual(client, h_field, C["id"])
    confirm_all_items(client, h_field, C["id"])
    assert client.post(f"/api/crew/permits/{C['id']}/check-in", headers=h_crew3, json={}).status_code == 200

    b = board(client)
    c_now = permit_by_code(b, C["code"])
    assert c_now["status"] == "active" and c_now["lane_no"] == 3
    c_zone = next(z for z in b["zones"] if z["start_m"] == 3650 and z["end_m"] == 4350)
    assert c_zone["actually_controlled"] is True

    # A/B 精确原子区段 + 共享段引用数 2，实际封闭联合长度 1200
    b = board(client)
    zone_map = {(z["start_m"], z["end_m"]): z for z in b["zones"]}
    assert (1850, 2450) in zone_map and (2450, 2550) in zone_map and (2550, 3050) in zone_map
    shared = zone_map[(2450, 2550)]
    assert shared["shared"] is True and shared["ref_count"] == 2
    assert {r["code"] for r in shared["refs"]} == {"YG-2026-001", "YG-2026-002"}
    ab_len = sum(zone_map[k]["length_m"] for k in [(1850, 2450), (2450, 2550), (2550, 3050)])
    assert ab_len == 1200
    assert all(zone_map[k]["actually_controlled"] for k in [(1850, 2450), (2450, 2550), (2550, 3050)])

    # ----------------- 场景 2：许可临时撤销 + 重新核发 + 旧回执 stale
    now = datetime.now()
    r = client.post(
        "/api/permits",
        headers=h_disp,
        json={
            "title": "临时撤销推演任务 E",
            "lane_no": 2,
            "work_start_m": 4700,
            "work_end_m": 5000,
            "work_start_at": (now - timedelta(hours=1)).isoformat(),
            "work_end_at": (now + timedelta(hours=8)).isoformat(),
            "strategy": "precise",
            "team_id": 1,
        },
    )
    assert r.status_code == 200, r.text
    E_id = r.json()["id"]
    assert client.post(f"/api/permits/{E_id}/approve", headers=h_disp, json={}).status_code == 200
    assert client.post(
        f"/api/permits/{E_id}/revoke", headers=h_disp, json={"reason": "现场发现突发情况，临时撤销"}
    ).status_code == 200

    # 撤销后禁止签到开工
    r = client.post(f"/api/crew/permits/{E_id}/check-in", headers=h_crew, json={})
    assert r.status_code == 409

    # 旧 rev1 的“解除回执”晚到：当前修订已 cancelled -> stale
    r = client.post(
        "/api/simulator/inject",
        headers=h_field,
        json={"permit_id": E_id, "revision_no": 1, "action": "remove", "result": "confirmed"},
    )
    assert r.status_code == 200
    assert r.json()["disposition"] == "stale"

    # 重新核发 rev2；旧回执依旧 stale；新清单必须重新确认
    r = client.post(f"/api/permits/{E_id}/reissue", headers=h_disp, json={"note": "情况排除，重新核发"})
    assert r.status_code == 200 and r.json()["current_revision"] == 2
    r = client.post(
        "/api/simulator/inject",
        headers=h_field,
        json={"permit_id": E_id, "revision_no": 1, "action": "remove", "result": "confirmed"},
    )
    assert r.json()["disposition"] == "stale"

    set_devices_manual(client, h_field, E_id)
    assert client.post(f"/api/crew/permits/{E_id}/check-in", headers=h_crew, json={}).status_code == 409
    confirm_all_items(client, h_field, E_id)
    assert client.post(f"/api/crew/permits/{E_id}/check-in", headers=h_crew, json={}).status_code == 200

    # ----------------- 场景 3：A 先撤、B 未退
    b = board(client)
    A = permit_by_code(b, A["code"])
    # 第一次撤场：6 人在场 + 5 台设备 -> 拒绝并列出名单
    r = client.post(f"/api/crew/permits/{A['id']}/withdraw", headers=h_crew)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert len(detail["people_on_site"]) == 6
    assert len(detail["equipment_on_site"]) == 5

    # 全员清点退场后，设备仍在 -> 依旧拒绝
    sid = A["session"]["id"]
    assert client.post(f"/api/crew/sessions/{sid}/check-out-all", headers=h_crew, json={}).status_code == 200
    r = client.post(f"/api/crew/permits/{A['id']}/withdraw", headers=h_crew)
    assert r.status_code == 409
    assert len(r.json()["detail"]["people_on_site"]) == 0
    assert len(r.json()["detail"]["equipment_on_site"]) == 5

    # 设备全部撤离 -> A 撤场成功
    b = board(client)
    A = permit_by_code(b, A["code"])
    for eq in A["session"]["equipment"]:
        r = client.post(f"/api/crew/equipment/{eq['id']}/remove", headers=h_crew, json={"removed": True})
        assert r.status_code == 200
    assert client.post(f"/api/crew/permits/{A['id']}/withdraw", headers=h_crew).status_code == 200

    # A 撤后实际封闭范围不变（防护保留），共享段仍被 B 引用
    b = board(client)
    zone_map = {(z["start_m"], z["end_m"]): z for z in b["zones"]}
    shared = zone_map[(2450, 2550)]
    assert shared["status"] == "active" and shared["ref_count"] == 2
    assert permit_by_code(b, A["code"])["status"] == "withdrawn"
    assert permit_by_code(b, B["code"])["status"] == "active"

    # A 单独申请通车 -> 被共享引用阻塞，不能生成确认
    r = client.get(f"/api/review/permits/{A['id']}/precheck", headers=h_rev)
    pre = r.json()
    assert pre["can_open"] is False
    group_codes = {g["code"] for g in pre["group"]}
    assert {"YG-2026-001", "YG-2026-002"} <= group_codes
    assert any(z["start_m"] == 2450 and z["end_m"] == 2550 for z in pre["shared_zones"])
    b_group = next(g for g in pre["group"] if g["code"] == "YG-2026-002")
    assert b_group["status"] == "active"
    assert "清点退场" in b_group["required_action"] or "撤场" in b_group["required_action"]

    r = client.post(f"/api/review/permits/{A['id']}/opening", headers=h_rev, json={})
    assert r.status_code == 409

    # ----------------- B 撤场后，复核员签发联合通车
    b = board(client)
    B = permit_by_code(b, B["code"])
    checkout_and_clear_equipment(client, h_crew, B)
    assert client.post(f"/api/crew/permits/{B['id']}/withdraw", headers=h_crew).status_code == 200

    pre = client.get(f"/api/review/permits/{A['id']}/precheck", headers=h_rev).json()
    assert pre["can_open"] is True

    # 调度员不能做复核通车（职责分离）
    assert client.post(f"/api/review/permits/{A['id']}/opening", headers=h_disp, json={}).status_code == 403

    r = client.post(
        f"/api/review/permits/{A['id']}/opening",
        headers=h_rev,
        json={"note": "回执齐全，A/B 联合段具备通车条件"},
    )
    assert r.status_code == 200, r.text
    opening_code = r.json()["opening_code"]

    b = board(client)
    assert permit_by_code(b, A["code"])["status"] == "opened"
    assert permit_by_code(b, B["code"])["status"] == "opened"
    a_opening = permit_by_code(b, A["code"])["opening"]
    assert a_opening["code"] == opening_code
    assert set(a_opening["permit_codes"]) == {"YG-2026-001", "YG-2026-002"}

    # A/B 区段全部释放；C 的第三车道封闭不受影响
    zone_map = {(z["start_m"], z["end_m"]): z for z in b["zones"]}
    for key in [(1850, 2450), (2450, 2550), (2550, 3050)]:
        assert zone_map[key]["status"] == "released", key
    c_zone = next(z for z in b["zones"] if z["start_m"] == 3650 and z["end_m"] == 4350)
    assert c_zone["status"] == "active" and c_zone["actually_controlled"] is True

    # ----------------- 场景 5：旧解除回执晚到 / 重传，不得重开许可
    remove_cmd = next(c for c in b["commands"] if c["action"] == "remove" and c["permit_id"] == A["id"])
    r = client.post(f"/api/simulator/commands/{remove_cmd['id']}/respond", headers=h_field, json={"result": "confirmed"})
    assert r.status_code == 200 and r.json()["disposition"] == "applied"
    rcpt_no = r.json()["receipt_no"]
    rcpt = db.scalar(select(Receipt).where(Receipt.receipt_no == rcpt_no))
    r = client.post(f"/api/simulator/receipts/{rcpt.id}/retransmit", headers=h_field)
    assert r.json()["disposition"] == "duplicate"

    # 不存在的修订号 -> stale
    r = client.post(
        "/api/simulator/inject",
        headers=h_rev,
        json={"permit_id": A["id"], "revision_no": 99, "action": "remove", "result": "confirmed",
              "note": "很晚才到的幽灵修订回执"},
    )
    assert r.json()["disposition"] == "stale"

    # 任何晚到回执都不能把已 opened 的 A 重开
    assert permit_by_code(board(client), A["code"])["status"] == "opened"

    # ----------------- 百米外包模式接口级核对：K1+820 E02 必须进入告知清单
    r = client.post(
        "/api/permits",
        headers=h_disp,
        json={
            "code": "YG-2026-U100",
            "title": "百米单元外包核对任务 F",
            "lane_no": 1,
            "work_start_m": 2000,
            "work_end_m": 2400,
            "work_start_at": datetime.now().isoformat(),
            "work_end_at": (datetime.now() + timedelta(hours=6)).isoformat(),
            "strategy": "unit100",
            "team_id": 1,
        },
    )
    assert r.status_code == 200, r.text
    F_id = r.json()["id"]
    r = client.post(f"/api/permits/{F_id}/approve", headers=h_disp, json={})
    assert r.status_code == 200
    f = next(p for p in board(client)["permits"] if p["id"] == F_id)
    rev = f["revisions"][-1]
    assert rev["control_range"] == [1800, 2600]
    ent_codes = {i["entrance"]["code"] for i in f["items"] if i.get("entrance")}
    assert "E02" in ent_codes  # 1820 入口被外包实际封闭，必须告知确认
