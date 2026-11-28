"""套餐报价、换菜、撤组件与菜单修订。

设计要点：
- 报价单固定菜单修订、菜品与口味；草稿不占料；
  接受时全部组件核验并原子预留，任一组件可售不足（如 C 售罄）整次失败。
- 已接受价款（OrderLine.accepted_total）是快照，不追随最新菜单。
- 厨房任务生成边界：接受报价立即展开全部固定工作项（见 README 决策记录）。
- 锁顺序：菜单修订行 → 桌次/报价/销售行 → 工作项 → 菜品行（按 code 排序），
  与 domain.py 中厨房开做（工作项 → 菜品）一致，避免死锁。
"""
import json

from sqlalchemy import func, select, text

from ..models import (
    Combo,
    ComboQuote,
    ComboSlot,
    Dish,
    DisposalTask,
    DiningSession,
    MenuRevision,
    OrderChange,
    OrderLine,
    OrderLineComponent,
    OrderRound,
    SlotSubstitution,
    Staff,
    WorkItem,
)
from .domain import (
    CANCELLED,
    COOKING,
    DISPOSAL,
    QUEUED,
    READY,
    SERVED,
    SERVING,
    DomainError,
    _maybe_end_round,
    _release_held,
    available,
    lock_dishes,
    log_event,
    validate_spec,
)

PACKAGE, SPLIT = "package", "split"


# ---------------- 菜单修订 ----------------

def current_revision(db) -> int:
    return db.scalar(select(func.max(MenuRevision.id))) or 0


def lock_menu(db) -> int:
    """锁定最新菜单修订行（序列化菜单变更与报价接受），返回当前修订号。"""
    return db.scalar(
        select(MenuRevision.id).order_by(MenuRevision.id.desc()).limit(1).with_for_update()
    ) or 0


def _bump_revision(db, note: str, ts: int, actor: str) -> int:
    rev = MenuRevision(note=note, created_at=ts)
    db.add(rev)
    db.flush()
    log_event(db, ts, "menu.updated", actor, None, {"revision": rev.id, "note": note})
    return rev.id


# ---------------- 菜单读取 ----------------

def _dish_brief(d: Dish) -> dict:
    return {
        "code": d.code,
        "name": d.name,
        "station": d.station,
        "price": d.price,
        "available": available(d),
        "spec_options": json.loads(d.spec_options),
    }


def menu_combos_out(db) -> dict:
    combos = db.scalars(select(Combo).where(Combo.active.is_(True)).order_by(Combo.code)).all()
    dishes = {d.code: d for d in db.scalars(select(Dish)).all()}
    out = []
    for c in combos:
        slots = db.scalars(
            select(ComboSlot).where(ComboSlot.combo_code == c.code).order_by(ComboSlot.sort)
        ).all()
        slot_out = []
        for s in slots:
            subs = db.scalars(
                select(SlotSubstitution).where(SlotSubstitution.slot_id == s.id)
            ).all()
            slot_out.append({
                "slot_key": s.slot_key,
                "name": s.name,
                "default_dish": _dish_brief(dishes[s.default_dish_code]),
                "substitutions": [
                    {"id": sub.id, "surcharge": sub.surcharge, "dish": _dish_brief(dishes[sub.dish_code])}
                    for sub in subs
                ],
            })
        out.append({"code": c.code, "name": c.name, "price": c.price, "slots": slot_out})
    return {"revision": current_revision(db), "combos": out}


def _combo_structure(db, combo_code: str):
    """当前菜单下套餐结构：{slot_key: (slot, {dish_code: surcharge})}，默认菜补差 0。"""
    slots = db.scalars(
        select(ComboSlot).where(ComboSlot.combo_code == combo_code).order_by(ComboSlot.sort)
    ).all()
    if not slots:
        raise DomainError(404, f"套餐 {combo_code} 不存在或已下架")
    struct = {}
    for s in slots:
        subs = db.scalars(select(SlotSubstitution).where(SlotSubstitution.slot_id == s.id)).all()
        choices = {s.default_dish_code: 0}
        for sub in subs:
            choices[sub.dish_code] = sub.surcharge
        struct[s.slot_key] = (s, choices)
    return struct


def _comp_snapshot(db, slot, dish: Dish, surcharge: int, spec: dict) -> dict:
    spec_text = validate_spec(dish, spec)
    return {
        "slot_key": slot.slot_key if slot else "",
        "slot_name": slot.name if slot else "",
        "dish_code": dish.code,
        "dish_name": dish.name,
        "spec": spec,
        "spec_text": spec_text,
        "unit_price": dish.price,
        "surcharge": surcharge,
    }


def _price_for(db, combo: Combo, struct, components: list[dict]) -> tuple[int, int]:
    """按当前菜单计算单份整包价与拆单价（整数分）。"""
    split_total = sum(c["unit_price"] for c in components)
    covered = {c["slot_key"] for c in components}
    if covered == set(struct.keys()) and components:
        package = combo.price + sum(c["surcharge"] for c in components)
    else:
        # 组件不再构成完整套餐（如撤组件后）：剩余部分按单点价报价
        package = split_total
    return package, split_total


# ---------------- 报价创建 ----------------

def _new_quote(db, session_id: int, kind: str, combo: Combo, qty: int,
               components: list[dict], ts: int, line_id=None,
               base_component_ids=None) -> ComboQuote:
    rev = current_revision(db)
    struct = _combo_structure(db, combo.code)
    unit_package, unit_split = _price_for(db, combo, struct, components)
    seq = db.execute(text("SELECT nextval('combo_quote_code_seq')")).scalar()
    q = ComboQuote(
        code=f"Q-{1000 + seq}",
        session_id=session_id,
        line_id=line_id,
        kind=kind,
        combo_code=combo.code,
        combo_name=combo.name,
        qty=qty,
        menu_revision=rev,
        unit_package=unit_package,
        unit_split=unit_split,
        package_total=unit_package * qty,
        split_total=unit_split * qty,
        components_snapshot=json.dumps(
            {"components": components, "base_component_ids": base_component_ids},
            ensure_ascii=False,
        ),
        status="draft",
        created_at=ts,
    )
    db.add(q)
    db.flush()
    return q


def create_combo_quote(db, session_id: int, payload: dict, ts: int) -> ComboQuote:
    """新套餐报价（草稿，不占料）。choices 覆盖每个槽位：默认菜或替换菜 + 口味。"""
    session = db.get(DiningSession, session_id)
    if session is None:
        raise DomainError(404, "桌次不存在")
    if session.status != "active":
        raise DomainError(409, f"桌次 {session.code} 已结束，不能再报价")
    combo = db.get(Combo, payload["combo_code"])
    if combo is None or not combo.active:
        raise DomainError(404, "套餐不存在或已下架")
    qty = payload.get("qty", 1)
    struct = _combo_structure(db, combo.code)
    dishes = {d.code: d for d in db.scalars(select(Dish)).all()}
    choices = {c["slot_key"]: c for c in payload["choices"]}
    if set(choices.keys()) != set(struct.keys()):
        raise DomainError(422, f"报价须覆盖全部槽位 {sorted(struct.keys())}")
    components = []
    for slot_key, (slot, allowed) in struct.items():
        ch = choices[slot_key]
        dish_code = ch["dish_code"]
        if dish_code not in allowed:
            raise DomainError(422, f"槽位「{slot.name}」不能换成 {dish_code}")
        dish = dishes.get(dish_code)
        if dish is None:
            raise DomainError(422, f"菜品 {dish_code} 不在当前菜单")
        components.append(_comp_snapshot(db, slot, dish, allowed[dish_code], ch["spec"]))
    q = _new_quote(db, session_id, "new", combo, qty, components, ts)
    log_event(db, ts, "quote.created", "customer", session_id,
              {"quote": q.code, "kind": "new", "combo": combo.code, "qty": qty,
               "revision": q.menu_revision})
    _record_change(db, session_id, None, q.id, "quote_created",
                   f"新套餐报价 {q.code}：{combo.name} ×{qty}，"
                   f"整包 {q.package_total} 分 / 拆单 {q.split_total} 分（菜单修订 r{q.menu_revision}）",
                   None, None, ts)
    return q


def _lock_active_combo_line(db, line_id: int) -> OrderLine:
    line = db.scalar(select(OrderLine).where(OrderLine.id == line_id).with_for_update())
    if line is None:
        raise DomainError(404, "销售行不存在")
    if line.kind != "combo":
        raise DomainError(422, "只有套餐销售行支持换菜/撤组件报价")
    if line.status != "active":
        raise DomainError(409, f"行 L{line.line_no} 当前状态 {line.status}，不能变更")
    return line


def _active_components(db, line_id: int) -> list[OrderLineComponent]:
    return db.scalars(
        select(OrderLineComponent).where(
            OrderLineComponent.line_id == line_id,
            OrderLineComponent.status == "active",
        ).order_by(OrderLineComponent.id)
    ).all()


def _reprice_kept(db, struct, dishes, comp: OrderLineComponent) -> dict:
    """保留组件按当前菜单重算补差与单点价（报价固定当前修订）。"""
    slot, allowed = struct[comp.slot_key]
    dish = dishes[comp.dish_code]
    surcharge = allowed.get(comp.dish_code, comp.surcharge)
    return {
        "slot_key": comp.slot_key,
        "slot_name": comp.slot_name,
        "dish_code": comp.dish_code,
        "dish_name": dish.name,
        "spec": json.loads(comp.spec_snapshot),
        "spec_text": comp.spec_text,
        "unit_price": dish.price,
        "surcharge": surcharge,
    }


def create_swap_quote(db, line_id: int, payload: dict, ts: int) -> ComboQuote:
    """换菜报价：把某槽位当前组件换成替换菜，整行按当前菜单重报价。"""
    line = _lock_active_combo_line(db, line_id)
    combo = db.get(Combo, line.combo_code)
    struct = _combo_structure(db, combo.code)
    slot_key, to_code, spec = payload["slot_key"], payload["to_dish_code"], payload["spec"]
    if slot_key not in struct:
        raise DomainError(422, f"槽位 {slot_key} 不在套餐 {combo.code} 中")
    slot, allowed = struct[slot_key]
    if to_code not in allowed:
        raise DomainError(422, f"槽位「{slot.name}」不能换成 {to_code}")
    comps = _active_components(db, line.id)
    target = next((c for c in comps if c.slot_key == slot_key), None)
    if target is None:
        raise DomainError(409, f"槽位「{slot.name}」当前没有有效组件，不能换菜")
    if target.dish_code == to_code:
        raise DomainError(422, "换菜目标与当前组件相同，无变化")
    dishes = {d.code: d for d in db.scalars(select(Dish)).all()}
    to_dish = dishes.get(to_code)
    if to_dish is None:
        raise DomainError(422, f"菜品 {to_code} 不在当前菜单")
    components = []
    for c in comps:
        if c.slot_key == slot_key:
            components.append(_comp_snapshot(db, slot, to_dish, allowed[to_code], spec))
        else:
            components.append(_reprice_kept(db, struct, dishes, c))
    q = _new_quote(db, line.session_id, "swap", combo, 1, components, ts,
                   line_id=line.id, base_component_ids=[c.id for c in comps])
    log_event(db, ts, "quote.created", "customer", line.session_id,
              {"quote": q.code, "kind": "swap", "line_no": line.line_no,
               "slot": slot_key, "from": target.dish_code, "to": to_code,
               "revision": q.menu_revision})
    _record_change(db, line.session_id, line.id, q.id, "quote_created",
                   f"换菜报价 {q.code}：L{line.line_no} {slot.name} "
                   f"{target.dish_name_snapshot}→{to_dish.name}，"
                   f"整包 {q.package_total} 分 / 拆单 {q.split_total} 分（菜单修订 r{q.menu_revision}）",
                   line.accepted_total, None, ts)
    return q


def create_remove_quote(db, line_id: int, payload: dict, ts: int) -> ComboQuote:
    """撤组件报价：移除某槽位组件后为剩余组件重新报价（整包必须走此流程重确认）。"""
    line = _lock_active_combo_line(db, line_id)
    combo = db.get(Combo, line.combo_code)
    struct = _combo_structure(db, combo.code)
    slot_key = payload["slot_key"]
    comps = _active_components(db, line.id)
    target = next((c for c in comps if c.slot_key == slot_key), None)
    if target is None:
        raise DomainError(409, f"槽位 {slot_key} 当前没有有效组件，不能撤下")
    dishes = {d.code: d for d in db.scalars(select(Dish)).all()}
    remaining = [_reprice_kept(db, struct, dishes, c) for c in comps if c.slot_key != slot_key]
    q = _new_quote(db, line.session_id, "remove", combo, 1, remaining, ts,
                   line_id=line.id, base_component_ids=[c.id for c in comps])
    log_event(db, ts, "quote.created", "customer", line.session_id,
              {"quote": q.code, "kind": "remove", "line_no": line.line_no,
               "slot": slot_key, "removed": target.dish_code, "revision": q.menu_revision})
    _record_change(db, line.session_id, line.id, q.id, "quote_created",
                   f"撤组件报价 {q.code}：L{line.line_no} 撤下 {target.slot_name}"
                   f"（{target.dish_name_snapshot}），剩余按当前菜单重报价 "
                   f"{q.package_total} 分（不是简单从 {line.accepted_total} 分减去单点价）",
                   line.accepted_total, None, ts)
    return q


def reject_quote(db, quote_id: int, actor: str, ts: int) -> ComboQuote:
    q = db.scalar(select(ComboQuote).where(ComboQuote.id == quote_id).with_for_update())
    if q is None:
        raise DomainError(404, "报价单不存在")
    if q.status != "draft":
        raise DomainError(409, f"报价 {q.code} 状态 {q.status}，不能拒绝")
    q.status = "rejected"
    log_event(db, ts, "quote.rejected", actor, q.session_id, {"quote": q.code})
    _record_change(db, q.session_id, q.line_id, q.id, "quote_rejected",
                   f"报价 {q.code} 被顾客拒绝", None, None, ts, actor=actor)
    return q


# ---------------- 报价接受 ----------------

def accept_quote(db, quote_id: int, sale_mode: str | None, dispatch_policy: str,
                 actor: str, ts: int) -> dict:
    q = db.scalar(select(ComboQuote).where(ComboQuote.id == quote_id).with_for_update())
    if q is None:
        raise DomainError(404, "报价单不存在")
    if q.status == "accepted":
        raise DomainError(409, f"报价 {q.code} 已接受过，重复接受不产生新效果")
    if q.status != "draft":
        raise DomainError(409, f"报价 {q.code} 状态 {q.status}，不能接受")
    rev = lock_menu(db)
    if q.menu_revision != rev:
        raise DomainError(
            409,
            f"菜单已修订（当前 r{rev}，报价 {q.code} 基于 r{q.menu_revision}），"
            "报价失效，请重新报价",
        )
    if q.kind == "new":
        result = _accept_new(db, q, sale_mode, dispatch_policy, actor, ts)
    else:
        result = _accept_change(db, q, actor, ts)
    return result


def _accept_new(db, q: ComboQuote, sale_mode: str, dispatch_policy: str,
                actor: str, ts: int) -> dict:
    if sale_mode not in (PACKAGE, SPLIT):
        raise DomainError(422, "新套餐报价接受时必须选择销售方式：package 整包 / split 拆单")
    session = db.scalar(
        select(DiningSession).where(DiningSession.id == q.session_id).with_for_update()
    )
    if session.status != "active":
        raise DomainError(409, f"桌次 {session.code} 已结束，不能接受报价")
    components = json.loads(q.components_snapshot)["components"]
    unit_total = q.unit_package if sale_mode == PACKAGE else q.unit_split

    # 原子核验并预留全部组件（任一不足整次失败）
    need = {}
    for c in components:
        need[c["dish_code"]] = need.get(c["dish_code"], 0) + q.qty
    dish_map = {d.code: d for d in lock_dishes(db, need.keys())}
    for code, qty in need.items():
        if available(dish_map[code]) < qty:
            raise DomainError(
                409,
                f"{dish_map[code].name} 可售不足：需要 {qty}，剩余 {available(dish_map[code])}；"
                "本次报价接受整次失败，未预留任何组件",
            )
    for code, qty in need.items():
        dish_map[code].reserved += qty

    round_no = db.query(OrderRound).filter_by(session_id=session.id).count() + 1
    rnd = OrderRound(session_id=session.id, round_no=round_no,
                     dispatch_policy=dispatch_policy, status="open", created_at=ts)
    db.add(rnd)
    db.flush()

    lines_out = []
    for _ in range(q.qty):
        line_no = session.next_line_no
        session.next_line_no += 1
        line = OrderLine(
            session_id=session.id,
            round_id=rnd.id,
            line_no=line_no,
            kind="combo",
            dish_code=q.combo_code,
            dish_name_snapshot=q.combo_name,
            spec_snapshot="{}",
            spec_text="；".join(c["dish_name"] for c in components),
            unit_price=unit_total,
            qty=1,
            original_qty=1,
            status="active",
            sale_mode=sale_mode,
            combo_code=q.combo_code,
            accepted_total=unit_total,
            quote_id=q.id,
            created_at=ts,
        )
        db.add(line)
        db.flush()
        for c in components:
            comp = OrderLineComponent(
                line_id=line.id,
                slot_key=c["slot_key"],
                slot_name=c["slot_name"],
                gen=1,
                dish_code=c["dish_code"],
                dish_name_snapshot=c["dish_name"],
                spec_snapshot=json.dumps(c["spec"], ensure_ascii=False),
                spec_text=c["spec_text"],
                unit_price=c["unit_price"],
                surcharge=c["surcharge"],
                status="active",
                created_at=ts,
            )
            db.add(comp)
            db.flush()
            db.add(WorkItem(
                code=f"WI-S{session.id}L{line_no}C{comp.id}-1",
                line_id=line.id,
                component_id=comp.id,
                session_id=session.id,
                round_id=rnd.id,
                station=dish_map[c["dish_code"]].station,
                seq=1,
                status=QUEUED,
            ))
        lines_out.append(line_no)
    q.sale_mode = sale_mode
    q.accepted_total = q.package_total if sale_mode == PACKAGE else q.split_total
    q.status = "accepted"
    q.accepted_at = ts
    mode_text = "整包" if sale_mode == PACKAGE else "拆单"
    log_event(db, ts, "quote.accepted", actor, session.id,
              {"quote": q.code, "kind": "new", "sale_mode": sale_mode,
               "lines": lines_out, "total": q.accepted_total, "revision": q.menu_revision})
    _record_change(db, session.id, None, q.id, "quote_accepted",
                   f"接受报价 {q.code}：{q.combo_name} ×{q.qty}，{mode_text}，"
                   f"应收 {q.accepted_total} 分；生成销售行 {lines_out} 并立即展开厨房工作项",
                   None, q.accepted_total, ts, actor=actor)
    return {"quote_id": q.id, "code": q.code, "sale_mode": sale_mode,
            "accepted_total": q.accepted_total, "round_id": rnd.id, "line_nos": lines_out}


def _accept_change(db, q: ComboQuote, actor: str, ts: int) -> dict:
    line = db.scalar(select(OrderLine).where(OrderLine.id == q.line_id).with_for_update())
    if line.status != "active":
        raise DomainError(409, f"行 L{line.line_no} 当前状态 {line.status}，不能应用报价")
    snap = json.loads(q.components_snapshot)
    new_components, base_ids = snap["components"], snap["base_component_ids"] or []
    comps = _active_components(db, line.id)
    if sorted(c.id for c in comps) != sorted(base_ids):
        raise DomainError(409, "报价基于的组件状态已变化（期间发生其他改单），请重新报价")
    mode = line.sale_mode  # 换菜/撤组件沿用销售行原销售方式
    new_total = q.package_total if mode == PACKAGE else q.split_total
    by_slot = {c["slot_key"]: c for c in new_components}

    removed, kept = [], []
    for c in comps:
        nc = by_slot.get(c.slot_key)
        if nc is None or nc["dish_code"] != c.dish_code or nc["spec"] != json.loads(c.spec_snapshot):
            removed.append(c)
        else:
            kept.append(c)
    added = [nc for nc in new_components
             if not any(k.slot_key == nc["slot_key"] for k in kept)]

    # 已送达的组件不能变更
    for c in removed:
        served = db.scalar(
            select(WorkItem.id).where(
                WorkItem.component_id == c.id, WorkItem.status == SERVED
            ).limit(1)
        )
        if served is not None:
            raise DomainError(409, f"组件 {c.dish_name_snapshot} 已送达，不能换/撤")

    # 统一锁涉及菜品（释放 + 新增预留），按 code 排序避免死锁
    dish_codes = {c.dish_code for c in removed} | {c["dish_code"] for c in added}
    dish_map = {d.code: d for d in lock_dishes(db, dish_codes)} if dish_codes else {}

    # 旧组件：未开做作废释放预留；已开做走处置（耗用不回库，顾客可见）
    released, disposed = 0, 0
    reason = "swap_replaced" if q.kind == "swap" else "component_removed"
    for c in removed:
        items = db.scalars(
            select(WorkItem).where(WorkItem.component_id == c.id)
            .order_by(WorkItem.id).with_for_update()
        ).all()
        for item in items:
            if item.status == QUEUED:
                item.status = CANCELLED
                dish_map[c.dish_code].reserved -= 1
                released += 1
            elif item.status in (COOKING, READY, SERVING):
                item.status = DISPOSAL
                db.add(DisposalTask(
                    work_item_id=item.id,
                    session_id=line.session_id,
                    reason=reason,
                    status="open",
                    created_at=ts,
                    note=f"报价 {q.code} 接受：{c.slot_name}「{c.dish_name_snapshot}」已开做，"
                         "换下转处置（耗用不回可售）",
                ))
                disposed += 1
        c.status = "swapped" if q.kind == "swap" else "cancelled"

    # 新组件：核验可售并原子预留（不足则整次失败，上述释放一并回滚）
    for nc in added:
        dish = dish_map[nc["dish_code"]]
        if available(dish) < 1:
            raise DomainError(
                409,
                f"{dish.name} 可售不足（剩余 {available(dish)}）；"
                "本次报价接受整次失败，旧组件保持原状",
            )
    gen_by_slot = {}
    for c in db.scalars(
        select(OrderLineComponent).where(OrderLineComponent.line_id == line.id)
    ).all():
        gen_by_slot[c.slot_key] = max(gen_by_slot.get(c.slot_key, 0), c.gen)
    for nc in added:
        dish = dish_map[nc["dish_code"]]
        dish.reserved += 1
        gen_by_slot[nc["slot_key"]] += 1
        comp = OrderLineComponent(
            line_id=line.id,
            slot_key=nc["slot_key"],
            slot_name=nc["slot_name"],
            gen=gen_by_slot[nc["slot_key"]],
            dish_code=nc["dish_code"],
            dish_name_snapshot=nc["dish_name"],
            spec_snapshot=json.dumps(nc["spec"], ensure_ascii=False),
            spec_text=nc["spec_text"],
            unit_price=nc["unit_price"],
            surcharge=nc["surcharge"],
            status="active",
            created_at=ts,
        )
        db.add(comp)
        db.flush()
        db.add(WorkItem(
            code=f"WI-S{line.session_id}L{line.line_no}C{comp.id}-1",
            line_id=line.id,
            component_id=comp.id,
            session_id=line.session_id,
            round_id=line.round_id,
            station=dish.station,
            seq=1,
            status=QUEUED,
        ))

    before = line.accepted_total
    line.accepted_total = new_total
    line.quote_id = q.id
    line.spec_text = "；".join(c["dish_name"] for c in new_components)
    if not new_components:
        # 全部组件撤完：销售行终结
        line.status = "cancelled"
        line.accepted_total = 0
        new_total = 0
    # 同一条销售行的其他草稿报价被取代
    for other in db.scalars(
        select(ComboQuote).where(
            ComboQuote.line_id == line.id, ComboQuote.status == "draft",
            ComboQuote.id != q.id,
        )
    ).all():
        other.status = "superseded"
    q.sale_mode = mode
    q.accepted_total = new_total
    q.status = "accepted"
    q.accepted_at = ts

    kind_text = "换菜" if q.kind == "swap" else "撤组件"
    log_event(db, ts, "quote.accepted", actor, line.session_id,
              {"quote": q.code, "kind": q.kind, "line_no": line.line_no,
               "sale_mode": mode, "total": new_total, "released": released,
               "disposed": disposed, "revision": q.menu_revision})
    _record_change(
        db, line.session_id, line.id, q.id, "quote_accepted",
        f"接受{kind_text}报价 {q.code}：L{line.line_no} 价款 {before}→{new_total} 分；"
        f"作废旧组件未开项 {released} 个、已开做转处置 {disposed} 个、新增组件 {len(added)} 个",
        before, new_total, ts, actor=actor,
        payload={"released": released, "disposed": disposed, "added": len(added)},
    )
    _release_held(db, line.round_id)
    _maybe_end_round(db, line.round_id, ts)
    return {"quote_id": q.id, "code": q.code, "sale_mode": mode,
            "accepted_total": new_total, "line_no": line.line_no,
            "released": released, "disposed": disposed, "added": len(added)}


# ---------------- 拆单组件独立取消 ----------------

def cancel_component(db, component_id: int, actor: str, ts: int) -> dict:
    """拆单销售行的未开做组件可独立取消，行价款按剩余组件单点价重算。"""
    probe = db.get(OrderLineComponent, component_id)
    if probe is None:
        raise DomainError(404, "组件不存在")
    line = db.scalar(
        select(OrderLine).where(OrderLine.id == probe.line_id).with_for_update()
    )
    comp = db.scalar(
        select(OrderLineComponent).where(OrderLineComponent.id == component_id).with_for_update()
    )
    if line.sale_mode != SPLIT:
        raise DomainError(409, "整包销售行不能单独取消组件，请使用撤组件报价整包重确认")
    if line.status != "active":
        raise DomainError(409, f"行 L{line.line_no} 当前状态 {line.status}，不能取消组件")
    if comp.status != "active":
        raise DomainError(409, "该组件已失效，重复取消不产生新效果")
    items = db.scalars(
        select(WorkItem).where(WorkItem.component_id == comp.id)
        .order_by(WorkItem.id).with_for_update()
    ).all()
    if any(i.status != QUEUED for i in items):
        raise DomainError(
            409,
            f"组件 {comp.dish_name_snapshot} 已开做，不能独立取消；"
            "请通过撤组件报价（已开做份走处置）或经理撤行处理",
        )
    dish = db.scalar(select(Dish).where(Dish.code == comp.dish_code).with_for_update())
    for item in items:
        item.status = CANCELLED
        dish.reserved -= 1
    comp.status = "cancelled"
    before = line.accepted_total
    remaining = _active_components(db, line.id)
    line.accepted_total = sum(c.unit_price for c in remaining)
    if not remaining:
        line.status = "cancelled"
        line.accepted_total = 0
    line.spec_text = "；".join(c.dish_name_snapshot for c in remaining) or "（已取消）"
    log_event(db, ts, "component.cancelled", actor, line.session_id,
              {"line_no": line.line_no, "component_id": comp.id,
               "dish": comp.dish_code, "total_after": line.accepted_total})
    _record_change(db, line.session_id, line.id, None, "component_cancelled",
                   f"拆单独立取消 L{line.line_no} 组件 {comp.slot_name}"
                   f"（{comp.dish_name_snapshot}，未开做释放预留）；"
                   f"行价款 {before}→{line.accepted_total} 分",
                   before, line.accepted_total, ts, actor=actor)
    _release_held(db, line.round_id)
    _maybe_end_round(db, line.round_id, ts)
    return {"component_id": comp.id, "line_no": line.line_no,
            "accepted_total": line.accepted_total, "line_status": line.status}


# ---------------- 菜单管理（变更即新修订） ----------------

def update_dish(db, code: str, fields: dict, staff: Staff, ts: int) -> Dish:
    lock_menu(db)
    dish = db.scalar(select(Dish).where(Dish.code == code).with_for_update())
    if dish is None:
        raise DomainError(404, f"菜品 {code} 不存在")
    changes = []
    if fields.get("price") is not None and fields["price"] != dish.price:
        if fields["price"] < 0:
            raise DomainError(422, "单价不能为负")
        changes.append(f"单价 {dish.price}→{fields['price']} 分")
        dish.price = fields["price"]
    if fields.get("daily_total") is not None and fields["daily_total"] != dish.daily_total:
        if fields["daily_total"] < dish.reserved + dish.consumed:
            raise DomainError(
                409,
                f"日总量不能低于已预留+已耗用（{dish.reserved}+{dish.consumed}）",
            )
        changes.append(f"日总量 {dish.daily_total}→{fields['daily_total']}")
        dish.daily_total = fields["daily_total"]
    if not changes:
        raise DomainError(422, "没有实际变更")
    _bump_revision(db, f"{dish.name}（{code}）：" + "；".join(changes), ts, staff.username)
    return dish


def update_substitution(db, sub_id: int, surcharge: int, staff: Staff, ts: int) -> SlotSubstitution:
    lock_menu(db)
    sub = db.scalar(
        select(SlotSubstitution).where(SlotSubstitution.id == sub_id).with_for_update()
    )
    if sub is None:
        raise DomainError(404, "替换关系不存在")
    if surcharge == sub.surcharge:
        raise DomainError(422, "补差没有变化")
    old = sub.surcharge
    sub.surcharge = surcharge
    _bump_revision(db, f"替换关系 #{sub_id}（{sub.dish_code}）补差 {old}→{surcharge} 分",
                   ts, staff.username)
    return sub


# ---------------- 改单记录 ----------------

def _record_change(db, session_id, line_id, quote_id, kind, summary,
                   price_before, price_after, ts, actor="customer", payload=None):
    db.add(OrderChange(
        session_id=session_id,
        line_id=line_id,
        quote_id=quote_id,
        kind=kind,
        summary=summary,
        price_before=price_before,
        price_after=price_after,
        actor=actor,
        ts=ts,
        payload=json.dumps(payload or {}, ensure_ascii=False),
    ))
