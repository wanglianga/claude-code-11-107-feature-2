import json

from sqlalchemy import select

from .models import (
    ComboQuote,
    Dish,
    DisposalTask,
    DiningSession,
    OrderChange,
    OrderLine,
    OrderLineComponent,
    OrderRound,
    Staff,
    WorkItem,
)
from .services.domain import ACTIVE_ITEM_STATES, available


def staff_out(s: Staff) -> dict:
    return {
        "id": s.id,
        "username": s.username,
        "name": s.name,
        "role": s.role,
        "station": s.station,
    }


def dish_out(d: Dish) -> dict:
    return {
        "code": d.code,
        "name": d.name,
        "station": d.station,
        "cook_seconds": d.cook_seconds,
        "max_wait_seconds": d.max_wait_seconds,
        "daily_total": d.daily_total,
        "reserved": d.reserved,
        "consumed": d.consumed,
        "available": available(d),
        "price": d.price,
        "spec_options": json.loads(d.spec_options),
    }


def item_out(db, i: WorkItem) -> dict:
    line = db.get(OrderLine, i.line_id)
    comp = db.get(OrderLineComponent, i.component_id) if i.component_id else None
    if comp is not None:
        dish_code = comp.dish_code
        dish_name = comp.dish_name_snapshot
        spec_text = comp.spec_text
    else:
        dish_code = line.dish_code
        dish_name = line.dish_name_snapshot
        spec_text = line.spec_text
    dish = db.get(Dish, dish_code)
    started_by = db.get(Staff, i.started_by) if i.started_by else None
    handed_by = db.get(Staff, i.handed_by) if i.handed_by else None
    served_by = db.get(Staff, i.served_by) if i.served_by else None
    return {
        "id": i.id,
        "code": i.code,
        "line_no": line.line_no,
        "line_id": i.line_id,
        "component_id": i.component_id,
        "seq": i.seq,
        "station": i.station,
        "dish_code": dish_code,
        "dish_name": dish_name,
        "spec_text": spec_text,
        "line_kind": line.kind,
        "combo_name": line.dish_name_snapshot if line.kind == "combo" else None,
        "sale_mode": line.sale_mode,
        "slot_name": comp.slot_name if comp else None,
        "slot_key": comp.slot_key if comp else None,
        "component_gen": comp.gen if comp else None,
        "cook_seconds": dish.cook_seconds,
        "max_wait_seconds": dish.max_wait_seconds,
        "status": i.status,
        "held": i.held,
        "started_at": i.started_at,
        "cook_due_at": i.cook_due_at,
        "ready_at": i.ready_at,
        "ready_deadline": i.ready_deadline,
        "handed_at": i.handed_at,
        "served_at": i.served_at,
        "started_by": started_by.name if started_by else None,
        "handed_by": handed_by.name if handed_by else None,
        "served_by": served_by.name if served_by else None,
    }


def component_out(db, comp: OrderLineComponent, with_items=True) -> dict:
    out = {
        "id": comp.id,
        "slot_key": comp.slot_key,
        "slot_name": comp.slot_name,
        "gen": comp.gen,
        "dish_code": comp.dish_code,
        "dish_name": comp.dish_name_snapshot,
        "spec": json.loads(comp.spec_snapshot),
        "spec_text": comp.spec_text,
        "unit_price": comp.unit_price,
        "surcharge": comp.surcharge,
        "status": comp.status,
    }
    if with_items:
        items = db.scalars(
            select(WorkItem).where(WorkItem.component_id == comp.id).order_by(WorkItem.id)
        ).all()
        out["items"] = [item_out(db, i) for i in items]
    return out


def line_out(db, line: OrderLine) -> dict:
    items = db.scalars(
        select(WorkItem).where(WorkItem.line_id == line.id).order_by(WorkItem.id)
    ).all()
    served = sum(1 for i in items if i.status == "served")
    in_progress = sum(1 for i in items if i.status in ACTIVE_ITEM_STATES)
    comps = db.scalars(
        select(OrderLineComponent)
        .where(OrderLineComponent.line_id == line.id)
        .order_by(OrderLineComponent.id)
    ).all()
    return {
        "id": line.id,
        "line_no": line.line_no,
        "round_id": line.round_id,
        "kind": line.kind,
        "dish_code": line.dish_code,
        "dish_name": line.dish_name_snapshot,
        "spec": json.loads(line.spec_snapshot),
        "spec_text": line.spec_text,
        "unit_price": line.unit_price,
        "qty": line.qty,
        "original_qty": line.original_qty,
        "remark": line.remark,
        "status": line.status,
        "sale_mode": line.sale_mode,
        "combo_code": line.combo_code,
        "accepted_total": line.accepted_total,
        "quote_id": line.quote_id,
        "served_qty": served,
        "in_progress_qty": in_progress,
        "items": [item_out(db, i) for i in items],
        "components": [component_out(db, c) for c in comps],
    }


def round_out(db, rnd: OrderRound) -> dict:
    lines = db.scalars(
        select(OrderLine).where(OrderLine.round_id == rnd.id).order_by(OrderLine.line_no)
    ).all()
    return {
        "id": rnd.id,
        "round_no": rnd.round_no,
        "dispatch_policy": rnd.dispatch_policy,
        "status": rnd.status,
        "created_at": rnd.created_at,
        "ended_at": rnd.ended_at,
        "lines": [line_out(db, l) for l in lines],
    }


def session_out(db, s: DiningSession, now: int) -> dict:
    rounds = db.scalars(
        select(OrderRound)
        .where(OrderRound.session_id == s.id)
        .order_by(OrderRound.round_no)
    ).all()
    items = db.scalars(
        select(WorkItem).where(WorkItem.session_id == s.id)
    ).all()
    # 顾客尚未收到：仍在流程中的份 + 转处置（永远收不到）的份
    not_received = [
        item_out(db, i)
        for i in items
        if i.status in ACTIVE_ITEM_STATES or i.status == "disposal"
    ]
    return {
        "id": s.id,
        "code": s.code,
        "physical_table_no": s.physical_table_no,
        "status": s.status,
        "created_at": s.created_at,
        "ended_at": s.ended_at,
        "sim_now": now,
        "rounds": [round_out(db, r) for r in rounds],
        "not_received_count": len(not_received),
        "not_received": not_received,
    }


def disposal_out(db, t: DisposalTask) -> dict:
    item = db.get(WorkItem, t.work_item_id)
    line = db.get(OrderLine, item.line_id)
    confirmer = db.get(Staff, t.confirmed_by) if t.confirmed_by else None
    return {
        "id": t.id,
        "work_item_code": item.code,
        "line_no": line.line_no,
        "session_code": db.get(DiningSession, t.session_id).code,
        "reason": t.reason,
        "status": t.status,
        "created_at": t.created_at,
        "confirmed_at": t.confirmed_at,
        "confirmed_by": confirmer.name if confirmer else None,
        "note": t.note,
    }


def quote_out(db, q: ComboQuote) -> dict:
    snap = json.loads(q.components_snapshot)
    line = db.get(OrderLine, q.line_id) if q.line_id else None
    return {
        "id": q.id,
        "code": q.code,
        "session_id": q.session_id,
        "line_id": q.line_id,
        "line_no": line.line_no if line else None,
        "kind": q.kind,
        "combo_code": q.combo_code,
        "combo_name": q.combo_name,
        "qty": q.qty,
        "menu_revision": q.menu_revision,
        "unit_package": q.unit_package,
        "unit_split": q.unit_split,
        "package_total": q.package_total,
        "split_total": q.split_total,
        "components": snap["components"],
        "sale_mode": q.sale_mode,
        "accepted_total": q.accepted_total,
        "status": q.status,
        "created_at": q.created_at,
        "accepted_at": q.accepted_at,
        # 两种销售方式的后果说明（同一需求下对照价格与后果）
        "consequences": {
            "package": "整包：保留套餐优惠（套餐价+补差）；任何换菜/撤组件都须整包重新报价并再次确认；撤组件按剩余内容重新报价，不是简单减单点价。",
            "split": "拆单：按各组件单点价合计（无套餐优惠）；未开做的组件可独立取消，行价款按剩余组件单点价重算；换菜仍须报价确认。",
        },
    }


def change_out(c: OrderChange) -> dict:
    return {
        "id": c.id,
        "ts": c.ts,
        "kind": c.kind,
        "line_id": c.line_id,
        "quote_id": c.quote_id,
        "summary": c.summary,
        "price_before": c.price_before,
        "price_after": c.price_after,
        "actor": c.actor,
        "payload": json.loads(c.payload),
    }


def relations_out(db, s: DiningSession) -> dict:
    """销售厨房关系视图：销售行 → 组件（槽位/菜品/价款快照）→ 厨房工作项。"""
    lines = db.scalars(
        select(OrderLine)
        .where(OrderLine.session_id == s.id)
        .order_by(OrderLine.line_no)
    ).all()
    lines_out = []
    for line in lines:
        comps = db.scalars(
            select(OrderLineComponent)
            .where(OrderLineComponent.line_id == line.id)
            .order_by(OrderLineComponent.id)
        ).all()
        if line.kind == "combo":
            comp_out = []
            for c in comps:
                items = db.scalars(
                    select(WorkItem).where(WorkItem.component_id == c.id).order_by(WorkItem.id)
                ).all()
                comp_out.append({
                    **component_out(db, c, with_items=False),
                    "work_items": [
                        {"id": i.id, "code": i.code, "station": i.station, "status": i.status}
                        for i in items
                    ],
                })
            kitchen_items = []
        else:
            comp_out = []
            items = db.scalars(
                select(WorkItem).where(WorkItem.line_id == line.id).order_by(WorkItem.id)
            ).all()
            kitchen_items = [
                {"id": i.id, "code": i.code, "station": i.station, "status": i.status,
                 "dish_code": line.dish_code}
                for i in items
            ]
        lines_out.append({
            "line_id": line.id,
            "line_no": line.line_no,
            "kind": line.kind,
            "status": line.status,
            "sale_mode": line.sale_mode,
            "name": line.dish_name_snapshot,
            "accepted_total": line.accepted_total,
            "components": comp_out,
            "work_items": kitchen_items,
        })
    return {"session_id": s.id, "code": s.code, "lines": lines_out}
