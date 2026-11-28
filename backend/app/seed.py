import json

from sqlalchemy import select

from .clock import get_now
from .database import session_scope
from .models import (
    Combo,
    ComboSlot,
    Dish,
    MenuRevision,
    SlotSubstitution,
    Staff,
)

DISHES = [
    {
        "code": "XH01",
        "name": "星焰小炒皇",
        "station": "HOT",
        "cook_seconds": 480,
        "max_wait_seconds": 600,
        "daily_total": 3,
        "price": 4800,
        "spec_options": {"辣度": ["微辣", "标准辣", "加倍辣"], "份量": ["标准份"]},
    },
    {
        "code": "JD02",
        "name": "翡翠水晶饺",
        "station": "STM",
        "cook_seconds": 120,
        "max_wait_seconds": 600,
        "daily_total": 5,
        "price": 2600,
        "spec_options": {"蘸料": ["姜醋", "红油"], "份量": ["标准份", "加量份"]},
    },
    {
        "code": "TL03",
        "name": "铁板黑椒牛柳",
        "station": "HOT",
        "cook_seconds": 420,
        "max_wait_seconds": 480,
        "daily_total": 2,
        "price": 6800,
        "spec_options": {"熟度": ["七分熟", "全熟"], "辣度": ["不辣", "微辣"]},
    },
    {
        "code": "SH04",
        "name": "山泉老火汤",
        "station": "STM",
        "cook_seconds": 600,
 "max_wait_seconds": 900,
        "daily_total": 4,
        "price": 3200,
        "spec_options": {"咸淡": ["清淡", "标准"]},
    },
    {
        "code": "BG05",
        "name": "冰霜鲜果杯",
        "station": "CLD",
        "cook_seconds": 60,
        "max_wait_seconds": 300,
        "daily_total": 6,
        "price": 1800,
        "spec_options": {"甜度": ["三分糖", "标准糖"]},
    },
    {
        "code": "DH06",
        "name": "招牌手作豆花",
        "station": "CLD",
        "cook_seconds": 90,
        "max_wait_seconds": 240,
        "daily_total": 4,
        "price": 1500,
        "spec_options": {"配料": ["红豆", "珍珠", "两者都要"]},
    },
    # ---- 套餐换菜题面用菜：A 单点 20 元、B 15 元、C 25 元（整数分） ----
    {
        "code": "PA01",
        "name": "香煎鸡腿排",  # 题面 A
        "station": "HOT",
        "cook_seconds": 300,
        "max_wait_seconds": 600,
        "daily_total": 20,
        "price": 2000,
        "spec_options": {"辣度": ["不辣", "微辣"]},
    },
    {
        "code": "PB01",
        "name": "奶油蘑菇汤",  # 题面 B
        "station": "STM",
        "cook_seconds": 120,
        "max_wait_seconds": 600,
        "daily_total": 20,
        "price": 1500,
        "spec_options": {"咸淡": ["清淡", "标准"]},
    },
    {
        "code": "PC01",
        "name": "黑松露薯泥",  # 题面 C
        "station": "CLD",
        "cook_seconds": 90,
        "max_wait_seconds": 300,
        "daily_total": 8,
        "price": 2500,
        "spec_options": {"温度": ["常温", "冰镇"]},
    },
]

# 套餐：A+B 整包 30 元（3000 分）；B 可换 C，补差 +10 元（1000 分）
COMBOS = [
    {
        "code": "MB01",
        "name": "午间轻食套餐",
        "price": 3000,
        "slots": [
            {"slot_key": "main", "name": "主菜", "default_dish_code": "PA01", "sort": 1,
             "substitutions": []},
            {"slot_key": "soup", "name": "配汤", "default_dish_code": "PB01", "sort": 2,
             "substitutions": [{"dish_code": "PC01", "surcharge": 1000}]},
        ],
    },
]

STAFF = [
    ("chef_hot", "123456", "贺灶", "chef", "HOT"),
    ("chef_hot2", "123456", "侯焱", "chef", "HOT"),
    ("chef_stm", "123456", "沈蒸", "chef", "STM"),
    ("chef_cld", "123456", "梁凉", "chef", "CLD"),
    ("runner_a", "123456", "阮传", "runner", None),
    ("runner_b", "123456", "饶达", "runner", None),
    ("manager", "123456", "管掌柜", "manager", None),
]


def seed():
    with session_scope() as db:
        if db.scalar(select(Dish).limit(1)) is None:
            for d in DISHES:
                db.add(
                    Dish(
                        code=d["code"],
                        name=d["name"],
                        station=d["station"],
                        cook_seconds=d["cook_seconds"],
                        max_wait_seconds=d["max_wait_seconds"],
                        daily_total=d["daily_total"],
                        reserved=0,
                        consumed=0,
                        price=d["price"],
                        spec_options=json.dumps(d["spec_options"], ensure_ascii=False),
                    )
                )
        if db.scalar(select(Combo).limit(1)) is None:
            for c in COMBOS:
                db.add(Combo(code=c["code"], name=c["name"], price=c["price"], active=True))
                for s in c["slots"]:
                    slot = ComboSlot(
                        combo_code=c["code"],
                        slot_key=s["slot_key"],
                        name=s["name"],
                        default_dish_code=s["default_dish_code"],
                        sort=s["sort"],
                    )
                    db.add(slot)
                    db.flush()
                    for sub in s["substitutions"]:
                        db.add(
                            SlotSubstitution(
                                slot_id=slot.id,
                                dish_code=sub["dish_code"],
                                surcharge=sub["surcharge"],
                            )
                        )
        now = get_now(db)
        if db.scalar(select(MenuRevision).limit(1)) is None:
            db.add(MenuRevision(note="初始菜单", created_at=now))
        existing = {s.username for s in db.scalars(select(Staff)).all()}
        for username, pw, name, role, station in STAFF:
            if username not in existing:
                db.add(
                    Staff(
                        username=username,
                        password=pw,
                        name=name,
                        role=role,
                        station=station,
                    )
                )
        get_now(db)
