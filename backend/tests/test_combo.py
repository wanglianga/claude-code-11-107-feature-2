"""套餐报价确认制换菜场景测试。

题面数字：A 单点 2000 分、B 1500 分、C 2500 分；A+B 套餐 3000 分；
B 换 C 补差 +1000 分 → A+C 整包 4000 分 / 拆单 4500 分。
生成边界决策：接受报价立即展开全部固定工作项（见 README）。
"""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.database import SessionLocal
from app.models import OrderLineComponent, WorkItem
from tests.conftest import dish, h, make_session

A_SPEC = {"辣度": "不辣"}
B_SPEC = {"咸淡": "标准"}
C_SPEC = {"温度": "常温"}


def choices_ab():
    return [
        {"slot_key": "main", "dish_code": "PA01", "spec": A_SPEC},
        {"slot_key": "soup", "dish_code": "PB01", "spec": B_SPEC},
    ]


def choices_ac():
    return [
        {"slot_key": "main", "dish_code": "PA01", "spec": A_SPEC},
        {"slot_key": "soup", "dish_code": "PC01", "spec": C_SPEC},
    ]


def new_quote(client, sid, choices, qty=1):
    r = client.post(f"/api/sessions/{sid}/combo-quotes",
                    json={"combo_code": "MB01", "qty": qty, "choices": choices})
    assert r.status_code == 200, r.text
    return r.json()


def accept(client, quote_id, mode=None, key=None, policy="batch"):
    body = {"dispatch_policy": policy}
    if mode:
        body["sale_mode"] = mode
    headers = {"Idempotency-Key": key} if key else {}
    return client.post(f"/api/quotes/{quote_id}/accept", json=body, headers=headers)


def swap_quote(client, line_id, to="PC01", spec=None):
    r = client.post(f"/api/lines/{line_id}/swap-quotes",
                    json={"slot_key": "soup", "to_dish_code": to, "spec": spec or C_SPEC})
    assert r.status_code == 200, r.text
    return r.json()


def remove_quote(client, line_id, slot="soup"):
    r = client.post(f"/api/lines/{line_id}/remove-quotes", json={"slot_key": slot})
    assert r.status_code == 200, r.text
    return r.json()


def relations(client, sid):
    return client.get(f"/api/sessions/{sid}/relations").json()


def combo_lines(client, sid):
    rel = relations(client, sid)
    return [l for l in rel["lines"] if l["kind"] == "combo"]


def active_comps(line):
    return [c for c in line["components"] if c["status"] == "active"]


def wi_counts():
    db = SessionLocal()
    rows = db.scalars(select(WorkItem)).all()
    by_status = {}
    for w in rows:
        by_status[w.status] = by_status.get(w.status, 0) + 1
    db.close()
    return len(rows), by_status


# ---------------- 报价：两种销售方式同需求对照价格与后果；草稿不占料 ----------------

def test_quote_shows_package_and_split_prices_and_reserves_nothing(client, tokens):
    s = make_session(client)
    # A+C：整包 3000+1000=4000（40 元），拆单 2000+2500=4500（45 元）
    q = new_quote(client, s["id"], choices_ac())
    assert q["package_total"] == 4000 and q["split_total"] == 4500
    assert q["unit_package"] == 4000 and q["unit_split"] == 4500
    assert q["status"] == "draft" and q["menu_revision"] >= 1
    assert "整包" in q["consequences"]["package"] and "拆单" in q["consequences"]["split"]
    comp = {c["slot_key"]: c for c in q["components"]}
    assert comp["main"]["unit_price"] == 2000 and comp["main"]["surcharge"] == 0
    assert comp["soup"]["unit_price"] == 2500 and comp["soup"]["surcharge"] == 1000
    assert comp["soup"]["spec"] == C_SPEC  # 报价固定菜品与口味

    # A+B：整包 3000（30 元），拆单 3500（35 元）
    q2 = new_quote(client, s["id"], choices_ab())
    assert q2["package_total"] == 3000 and q2["split_total"] == 3500

    # 草稿不占料：可售/预留不变
    for code in ("PA01", "PB01", "PC01"):
        d = dish(client, code)
        assert d["reserved"] == 0 and d["consumed"] == 0


def test_accept_package_and_split_totals(client, tokens):
    s = make_session(client)
    # 整包接受 A+C：应收 4000（保留套餐优惠）
    q = new_quote(client, s["id"], choices_ac())
    r = accept(client, q["id"], "package")
    assert r.status_code == 200, r.text
    assert r.json()["accepted_total"] == 4000
    line = combo_lines(client, s["id"])[0]
    assert line["sale_mode"] == "package" and line["accepted_total"] == 4000
    comps = {c["slot_key"]: c for c in active_comps(line)}
    assert comps["main"]["dish_code"] == "PA01" and comps["soup"]["dish_code"] == "PC01"
    # 立即展开：每个组件一个厨房工作项，销售行→组件→工作项分开关联
    wi = [w for c in line["components"] for w in c["work_items"]]
    assert len(wi) == 2 and all(w["status"] == "queued" for w in wi)
    assert dish(client, "PA01")["reserved"] == 1
    assert dish(client, "PC01")["reserved"] == 1

    # 拆单接受 A+C：应收 4500（单点价合计）
    q2 = new_quote(client, s["id"], choices_ac())
    r2 = accept(client, q2["id"], "split")
    assert r2.status_code == 200 and r2.json()["accepted_total"] == 4500
    line2 = [l for l in combo_lines(client, s["id"]) if l["sale_mode"] == "split"][0]
    assert line2["accepted_total"] == 4500

    # 新套餐报价接受时必须选定销售方式
    q3 = new_quote(client, s["id"], choices_ab())
    r3 = accept(client, q3["id"])
    assert r3.status_code == 422


# ---------------- 整包换菜：整包重确认；撤 C 为剩余 A 重报价（不能 40-25） ----------------

def test_package_swap_requotes_whole_package(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab())
    accept(client, q["id"], "package")
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 3000

    sq = swap_quote(client, line["line_id"])
    assert sq["package_total"] == 4000 and sq["split_total"] == 4500  # 两种价都给出
    r = accept(client, sq["id"])
    assert r.status_code == 200, r.text
    assert r.json()["accepted_total"] == 4000 and r.json()["sale_mode"] == "package"

    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 4000  # 整包重确认后的价款
    comps = {c["slot_key"]: c for c in line["components"]}
    assert comps["main"]["status"] == "active"
    assert comps["soup"]["status"] == "active" and comps["soup"]["dish_code"] == "PC01"
    # 旧 B 组件被换下，其未开做工作项作废；C 只生成一份
    b_gens = [c for c in line["components"] if c["dish_code"] == "PB01"]
    assert len(b_gens) == 1 and b_gens[0]["status"] == "swapped"
    b_items = [w for c in line["components"] if c["dish_code"] == "PB01" for w in c["work_items"]]
    assert [w["status"] for w in b_items] == ["cancelled"]
    c_items = [w for c in line["components"] if c["dish_code"] == "PC01" for w in c["work_items"]]
    assert len(c_items) == 1 and c_items[0]["status"] == "queued"
    # 份量：B 预留释放、C 预留 +1
    assert dish(client, "PB01")["reserved"] == 0
    assert dish(client, "PC01")["reserved"] == 1
    # 改单记录可说明每次变化
    changes = client.get(f"/api/sessions/{s['id']}/changes").json()
    kinds = [c["kind"] for c in changes]
    assert "quote_created" in kinds and "quote_accepted" in kinds
    accepted = next(c for c in changes if c["kind"] == "quote_accepted" and c["quote_id"] == sq["id"])
    assert accepted["price_before"] == 3000 and accepted["price_after"] == 4000


def test_package_remove_c_requotes_remaining_a_not_simple_subtraction(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ac())
    accept(client, q["id"], "package")
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 4000

    rq = remove_quote(client, line["line_id"])
    # 剩余 A 重新报价 = A 单点 2000，绝不是 4000-2500=1500
    assert rq["package_total"] == 2000 and rq["package_total"] != 4000 - 2500
    r = accept(client, rq["id"])
    assert r.status_code == 200, r.text
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 2000
    comps = active_comps(line)
    assert len(comps) == 1 and comps[0]["dish_code"] == "PA01"
    assert dish(client, "PC01")["reserved"] == 0  # C 未开做，预留释放
    changes = client.get(f"/api/sessions/{s['id']}/changes").json()
    accepted = next(c for c in changes if c["kind"] == "quote_accepted" and c["quote_id"] == rq["id"])
    assert accepted["price_before"] == 4000 and accepted["price_after"] == 2000


# ---------------- 拆单：未开做组件独立取消 ----------------

def test_split_cancel_unstarted_component_independently(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ac())
    accept(client, q["id"], "split")
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 4500
    c_comp = next(c for c in active_comps(line) if c["dish_code"] == "PC01")

    r = client.post(f"/api/components/{c_comp['id']}/cancel")
    assert r.status_code == 200, r.text
    assert r.json()["accepted_total"] == 2000  # 4500 - C 单点 2500
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 2000
    assert [c["dish_code"] for c in active_comps(line)] == ["PA01"]
    assert dish(client, "PC01")["reserved"] == 0


def test_package_line_cannot_direct_cancel_component(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ac())
    accept(client, q["id"], "package")
    line = combo_lines(client, s["id"])[0]
    c_comp = next(c for c in active_comps(line) if c["dish_code"] == "PC01")
    r = client.post(f"/api/components/{c_comp['id']}/cancel")
    assert r.status_code == 409 and "整包" in r.json()["detail"]


# ---------------- 生成边界：10 份两组件套餐，5 份 B 换 C（立即展开） ----------------

def test_ten_combos_five_swaps_immediate_expansion_counts(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab(), qty=10)
    assert q["package_total"] == 30000 and q["split_total"] == 35000
    r = accept(client, q["id"], "package")
    assert r.status_code == 200, r.text
    assert len(r.json()["line_nos"]) == 10

    # 立即展开：接受即生成 10×2=20 个固定工作项，厨房即刻看清任务
    total, by_status = wi_counts()
    assert total == 20 and by_status == {"queued": 20}
    assert dish(client, "PA01")["reserved"] == 10
    assert dish(client, "PB01")["reserved"] == 10

    # 其中 5 份 B 换 C：每份一次报价确认
    lines = combo_lines(client, s["id"])
    assert len(lines) == 10
    for line in lines[:5]:
        sq = swap_quote(client, line["line_id"])
        rr = accept(client, sq["id"])
        assert rr.status_code == 200, rr.text

    # 立即展开的账面：先 20 项，作废 5 个 B，再加 5 个 C → 累计创建 25，有效 20
    total, by_status = wi_counts()
    assert total == 25
    assert by_status.get("queued") == 20 and by_status.get("cancelled") == 5
    # 有效组件与预留份量：10A + 5B + 5C
    assert dish(client, "PA01")["reserved"] == 10
    assert dish(client, "PB01")["reserved"] == 5
    assert dish(client, "PC01")["reserved"] == 5
    lines = combo_lines(client, s["id"])
    for line in lines[:5]:
        assert line["accepted_total"] == 4000  # 换 C 后整包 40 元
        assert sorted(c["dish_code"] for c in active_comps(line)) == ["PA01", "PC01"]
    for line in lines[5:]:
        assert line["accepted_total"] == 3000
        assert sorted(c["dish_code"] for c in active_comps(line)) == ["PA01", "PB01"]


# ---------------- 并发：领 B 与换 C 同时提交，只能有一个有效结果 ----------------

def _accept_ab_package(client):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab())
    accept(client, q["id"], "package")
    line = combo_lines(client, s["id"])[0]
    b_comp = next(c for c in active_comps(line) if c["dish_code"] == "PB01")
    b_item = b_comp["work_items"][0]
    return s, line, b_comp, b_item


def test_start_then_swap_disposes_started_b(client, tokens):
    """时序一：厨房先领到 B（开做），换菜仍成功但 B 走处置，不能回到未做。"""
    s, line, b_comp, b_item = _accept_ab_package(client)
    r = client.post("/api/kitchen/start", json={"item_ids": [b_item["id"]]},
                    headers=h(tokens["chef_stm"]))
    assert r.status_code == 200
    sq = swap_quote(client, line["line_id"])
    rr = accept(client, sq["id"])
    assert rr.status_code == 200 and rr.json()["disposed"] == 1
    rel = relations(client, s["id"])
    items = {w["code"]: w for l in rel["lines"] for c in l["components"] for w in c["work_items"]}
    assert items[b_item["code"]]["status"] == "disposal"  # 已开做 → 处置，不回到未做
    c_items = [w for l in rel["lines"] for c in l["components"]
               if c["dish_code"] == "PC01" for w in c["work_items"]]
    assert len(c_items) == 1 and c_items[0]["status"] == "queued"
    assert dish(client, "PB01")["consumed"] == 1  # 耗用不回库
    # 处置顾客可见
    detail = client.get(f"/api/sessions/{s['id']}").json()
    assert any(i["status"] == "disposal" and i["dish_code"] == "PB01"
               for i in detail["not_received"])
    tasks = client.get("/api/disposals", headers=h(tokens["manager"])).json()
    assert any(t["reason"] == "swap_replaced" and t["status"] == "open" for t in tasks)


def test_swap_then_start_is_rejected(client, tokens):
    """时序二：换菜先接受，B 工作项已作废，厨房再领 B 被拒。"""
    s, line, b_comp, b_item = _accept_ab_package(client)
    sq = swap_quote(client, line["line_id"])
    rr = accept(client, sq["id"])
    assert rr.status_code == 200 and rr.json()["released"] == 1
    r = client.post("/api/kitchen/start", json={"item_ids": [b_item["id"]]},
                    headers=h(tokens["chef_stm"]))
    assert r.status_code == 409  # 同一份不能再被领去做 B
    assert dish(client, "PB01")["consumed"] == 0


def test_start_and_swap_race_single_valid_outcome(client, tokens):
    """并发：领 B 与换 C 同时提交。无论谁先到，同一份菜只能有一个有效结果。"""
    from fastapi.testclient import TestClient
    from app.main import app

    s, line, b_comp, b_item = _accept_ab_package(client)
    sq = swap_quote(client, line["line_id"])
    chef = tokens["chef_stm"]

    def do_start():
        with TestClient(app) as c:
            return c.post("/api/kitchen/start", json={"item_ids": [b_item["id"]]},
                          headers={"Authorization": f"Bearer {chef}"}).status_code

    def do_swap():
        with TestClient(app) as c:
            return c.post(f"/api/quotes/{sq['id']}/accept", json={}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_start = pool.submit(do_start)
        f_swap = pool.submit(do_swap)
        start_code, swap_code = f_start.result(), f_swap.result()

    assert swap_code == 200  # 换菜确认总是生效（区别只在旧 B 的去向）
    assert start_code in (200, 409)
    rel = relations(client, s["id"])
    comps = [c for l in rel["lines"] for c in l["components"]]
    b_comps = [c for c in comps if c["dish_code"] == "PB01"]
    c_comps = [c for c in comps if c["dish_code"] == "PC01"]
    # C 只生成一份且有效；B 只有一代且已失效（swapped）
    assert len(c_comps) == 1 and c_comps[0]["status"] == "active"
    assert len(c_comps[0]["work_items"]) == 1
    assert len(b_comps) == 1 and b_comps[0]["status"] == "swapped"
    b_status = b_comps[0]["work_items"][0]["status"]
    if start_code == 200:
        # 厨房先领到：B 已开做 → 转处置，耗用不回库
        assert b_status == "disposal"
        assert dish(client, "PB01")["consumed"] == 1
    else:
        # 换菜先接受：B 未开项作废，厨房领取失败
        assert b_status == "cancelled"
        assert dish(client, "PB01")["consumed"] == 0
    # 绝不会出现同一份既在做 B 又在做 C：B 的工作项只有一个且已终结
    assert len(b_comps[0]["work_items"]) == 1


# ---------------- 循环换菜：每次重报价，工作项编号不复用 ----------------

def test_circular_swaps_create_and_void_each_generation(client, tokens):
    s, line, b_comp, b_item = _accept_ab_package(client)
    # B→C（4000）→B（3000）→C（4000）
    sq1 = swap_quote(client, line["line_id"], to="PC01", spec=C_SPEC)
    accept(client, sq1["id"])
    assert combo_lines(client, s["id"])[0]["accepted_total"] == 4000
    sq2 = swap_quote(client, line["line_id"], to="PB01", spec=B_SPEC)
    assert sq2["package_total"] == 3000  # 换回默认菜无补差
    accept(client, sq2["id"])
    assert combo_lines(client, s["id"])[0]["accepted_total"] == 3000
    sq3 = swap_quote(client, line["line_id"], to="PC01", spec=C_SPEC)
    accept(client, sq3["id"])
    line_now = combo_lines(client, s["id"])[0]
    assert line_now["accepted_total"] == 4000

    comps = line_now["components"]
    # 组件代际：A(g1) + B(g1) + C(g2) + B(g3) + C(g4)，只有最新一代有效
    assert len(comps) == 5
    active = active_comps(line_now)
    assert sorted(c["dish_code"] for c in active) == ["PA01", "PC01"]
    # 工作项：每次换菜作废旧未开项并新建，编号不复用
    codes = [w["code"] for c in comps for w in c["work_items"]]
    assert len(codes) == len(set(codes)) == 5
    statuses = sorted(w["status"] for c in comps for w in c["work_items"])
    assert statuses == ["cancelled", "cancelled", "cancelled", "queued", "queued"]
    # 最终预留：A 1、C 1，B 0
    assert dish(client, "PA01")["reserved"] == 1
    assert dish(client, "PB01")["reserved"] == 0
    assert dish(client, "PC01")["reserved"] == 1


# ---------------- 补差变化：旧报价失效，已接受价款不追随最新菜单 ----------------

def _sub_id(client):
    menu = client.get("/api/menu/combos").json()
    mb01 = next(c for c in menu["combos"] if c["code"] == "MB01")
    soup = next(s for s in mb01["slots"] if s["slot_key"] == "soup")
    return soup["substitutions"][0]["id"], menu["revision"]


def test_surcharge_change_expires_draft_but_not_accepted(client, tokens):
    s = make_session(client)
    # 先接受一份 A+B 整包（3000），价款应冻结
    q0 = new_quote(client, s["id"], choices_ab())
    accept(client, q0["id"], "package")
    line = combo_lines(client, s["id"])[0]

    # 换菜草稿报价（补差 1000 → 整包 4000）
    sq = swap_quote(client, line["line_id"])
    assert sq["package_total"] == 4000

    # 经理把 B→C 补差改为 1500：菜单修订 +1
    sub_id, rev = _sub_id(client)
    r = client.patch(f"/api/menu/substitutions/{sub_id}", json={"surcharge": 1500},
                     headers=h(tokens["manager"]))
    assert r.status_code == 200 and r.json()["revision"] == rev + 1

    # 旧草稿报价失效：固定修订，不能接受
    rr = accept(client, sq["id"])
    assert rr.status_code == 409 and "重新报价" in rr.json()["detail"]
    # 已接受的行价款不追随最新菜单
    assert combo_lines(client, s["id"])[0]["accepted_total"] == 3000
    # 重新报价按新补差：3000+1500=4500
    sq2 = swap_quote(client, line["line_id"])
    assert sq2["package_total"] == 4500 and sq2["split_total"] == 4500
    rr2 = accept(client, sq2["id"])
    assert rr2.status_code == 200
    assert combo_lines(client, s["id"])[0]["accepted_total"] == 4500


def test_accepted_price_immune_to_menu_price_change(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab())
    accept(client, q["id"], "package")
    line = combo_lines(client, s["id"])[0]
    assert line["accepted_total"] == 3000

    # A 单点价 2000→9999：已接受价款不变；新拆单报价追随新菜单
    r = client.patch("/api/menu/dishes/PA01", json={"price": 9999},
                     headers=h(tokens["manager"]))
    assert r.status_code == 200
    assert combo_lines(client, s["id"])[0]["accepted_total"] == 3000
    q2 = new_quote(client, s["id"], choices_ab())
    assert q2["unit_package"] == 3000  # 套餐价本身未变
    assert q2["unit_split"] == 9999 + 1500  # 拆单按最新单点价


# ---------------- 重复接受：幂等 ----------------

def test_duplicate_accept_idempotent(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab())
    r1 = accept(client, q["id"], "package", key="accept-key-1")
    assert r1.status_code == 200
    # 同幂等键重放：返回首次结果，不产生新工作项
    r2 = accept(client, q["id"], "package", key="accept-key-1")
    assert r2.status_code == 200 and r2.json() == r1.json()
    total, _ = wi_counts()
    assert total == 2
    # 无幂等键重复接受：状态机拒绝
    r3 = accept(client, q["id"], "package")
    assert r3.status_code == 409 and "重复接受" in r3.json()["detail"]
    total, _ = wi_counts()
    assert total == 2
    assert dish(client, "PA01")["reserved"] == 1  # 预留不重复


# ---------------- C 售罄：整次失败，旧组件不动 ----------------

def test_c_sold_out_fails_whole_accept(client, tokens):
    s = make_session(client)
    q0 = new_quote(client, s["id"], choices_ab())
    accept(client, q0["id"], "package")
    line = combo_lines(client, s["id"])[0]

    # C 日总量调为 0（售罄），菜单修订 +1
    r = client.patch("/api/menu/dishes/PC01", json={"daily_total": 0},
                     headers=h(tokens["manager"]))
    assert r.status_code == 200

    # 换菜报价（新修订）→ 接受时 C 不足：整次失败
    sq = swap_quote(client, line["line_id"])
    rr = accept(client, sq["id"])
    assert rr.status_code == 409 and "整次失败" in rr.json()["detail"]
    # 旧 B 组件与工作项保持原状，预留不变
    line = combo_lines(client, s["id"])[0]
    assert sorted(c["dish_code"] for c in active_comps(line)) == ["PA01", "PB01"]
    assert dish(client, "PB01")["reserved"] == 1
    assert dish(client, "PC01")["reserved"] == 0
    total, by_status = wi_counts()
    assert total == 2 and by_status == {"queued": 2}

    # 新套餐报价含 C 也整次失败：A 不被预留
    q2 = new_quote(client, s["id"], choices_ac())
    rr2 = accept(client, q2["id"], "package")
    assert rr2.status_code == 409 and "整次失败" in rr2.json()["detail"]
    assert dish(client, "PA01")["reserved"] == 1  # 只有第一单的一份


# ---------------- 开做后换回：已开做走处置，报价变化不能使其回到未做 ----------------

def test_swap_back_after_started_never_revives_disposed_item(client, tokens):
    s, line, b_comp, b_item = _accept_ab_package(client)
    client.post("/api/kitchen/start", json={"item_ids": [b_item["id"]]},
                headers=h(tokens["chef_stm"]))
    # B 开做后换 C：B 转处置
    sq1 = swap_quote(client, line["line_id"], to="PC01", spec=C_SPEC)
    accept(client, sq1["id"])
    # 再换回 B：C 未开做作废，新建一代 B；原 B 处置项不复活
    sq2 = swap_quote(client, line["line_id"], to="PB01", spec=B_SPEC)
    rr = accept(client, sq2["id"])
    assert rr.status_code == 200
    rel = relations(client, s["id"])
    comps = [c for l in rel["lines"] for c in l["components"]]
    b_comps = [c for c in comps if c["dish_code"] == "PB01"]
    assert len(b_comps) == 2  # 原 B（已处置）+ 新 B
    old_b = next(c for c in b_comps if c["work_items"][0]["code"] == b_item["code"])
    new_b = next(c for c in b_comps if c["work_items"][0]["code"] != b_item["code"])
    assert old_b["status"] == "swapped" and old_b["work_items"][0]["status"] == "disposal"
    assert new_b["status"] == "active" and new_b["work_items"][0]["status"] == "queued"
    # 报价变化没有使已开做的菜回到未做
    assert dish(client, "PB01")["consumed"] == 1
    assert dish(client, "PB01")["reserved"] == 1  # 新 B 预留
    assert dish(client, "PC01")["reserved"] == 0  # C 未开做释放


# ---------------- 报价基于的组件状态变化后接受被拒 ----------------

def test_concurrent_accepts_compete_for_last_c(client, tokens):
    """两份含 C 的报价并发接受，C 只剩 1 份：恰好一个成功，预留不超卖。"""
    from fastapi.testclient import TestClient
    from app.main import app

    # C 只剩 1 份可售
    cur = dish(client, "PC01")
    r = client.patch("/api/menu/dishes/PC01",
                     json={"daily_total": cur["reserved"] + cur["consumed"] + 1},
                     headers=h(tokens["manager"]))
    assert r.status_code == 200
    s1, s2 = make_session(client, "CC1"), make_session(client, "CC2")
    q1 = new_quote(client, s1["id"], choices_ac())
    q2 = new_quote(client, s2["id"], choices_ac())

    def acc(qid):
        with TestClient(app) as c:
            return c.post(f"/api/quotes/{qid}/accept",
                          json={"sale_mode": "package"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(acc, [q1["id"], q2["id"]]))
    assert sorted(codes) == [200, 409]  # 恰好一桌抢到 C
    assert dish(client, "PC01")["reserved"] == 1
    # 失败方无任何残留：A 也只被成功方预留
    assert dish(client, "PA01")["reserved"] == 1


def test_concurrent_accept_same_quote_only_one_wins(client, tokens):
    """同一报价被并发接受（如双击/重试风暴）：只有一个生效。"""
    from fastapi.testclient import TestClient
    from app.main import app

    s = make_session(client)
    q = new_quote(client, s["id"], choices_ab())

    def acc(_):
        with TestClient(app) as c:
            return c.post(f"/api/quotes/{q['id']}/accept",
                          json={"sale_mode": "package"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(acc, [1, 2]))
    assert sorted(codes) == [200, 409]
    total, by_status = wi_counts()
    assert total == 2 and by_status == {"queued": 2}  # 只展开一次
    assert dish(client, "PA01")["reserved"] == 1


# ---------------- 报价基于的组件状态变化后接受被拒 ----------------

def test_swap_quote_stale_after_other_change(client, tokens):
    s = make_session(client)
    q = new_quote(client, s["id"], choices_ac())
    accept(client, q["id"], "split")
    line = combo_lines(client, s["id"])[0]
    # 针对当前组件的换菜报价（C→B）
    sq = swap_quote(client, line["line_id"], to="PB01", spec=B_SPEC)
    # 期间独立取消了 A 组件：报价基于的组件集合已变化
    a_comp = next(c for c in active_comps(line) if c["dish_code"] == "PA01")
    r = client.post(f"/api/components/{a_comp['id']}/cancel")
    assert r.status_code == 200
    rr = accept(client, sq["id"])
    assert rr.status_code == 409 and "组件状态已变化" in rr.json()["detail"]

    # 同一行两个换菜草稿：接受一个，另一个被取代
    s2 = make_session(client, "S2")
    q2 = new_quote(client, s2["id"], choices_ab())
    accept(client, q2["id"], "package")
    line2 = combo_lines(client, s2["id"])[0]
    sq_a = swap_quote(client, line2["line_id"], to="PC01", spec=C_SPEC)
    sq_b = swap_quote(client, line2["line_id"], to="PC01", spec={"温度": "冰镇"})
    assert accept(client, sq_a["id"]).status_code == 200
    rr2 = accept(client, sq_b["id"])
    assert rr2.status_code == 409  # 已被取代，不能重复生效
