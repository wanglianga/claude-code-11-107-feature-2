from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, relationship

from .config import settings


class Base(DeclarativeBase):
    pass


class SimClock(Base):
    __tablename__ = "sim_clock"
    id = Column(Integer, primary_key=True)
    now = Column(Integer, nullable=False, default=0)  # 模拟秒，自模拟纪元起


class Dish(Base):
    """虚构菜单。可售份数 = daily_total - reserved - consumed。"""

    __tablename__ = "menu_dishes"

    code = Column(String(16), primary_key=True)
    name = Column(String(64), nullable=False)
    station = Column(String(16), nullable=False)  # HOT/STM/CLD/STD
    cook_seconds = Column(Integer, nullable=False)
    max_wait_seconds = Column(Integer, nullable=False)  # 做好后允许等待，超出转处置
    daily_total = Column(Integer, nullable=False)
    reserved = Column(Integer, nullable=False, default=0)
    consumed = Column(Integer, nullable=False, default=0)
    price = Column(Integer, nullable=False)
    spec_options = Column(Text, nullable=False)  # JSON: {"辣度": [...], "份量": [...]}


class MenuRevision(Base):
    """菜单修订：任何菜单变更（单点价/补差/日总量/套餐价）插入一行，id 即修订号。

    报价单固定创建时的修订号；接受报价时若修订号已变，报价作废需重新报价。
    """

    __tablename__ = "menu_revisions"

    id = Column(Integer, primary_key=True)
    note = Column(String(128), nullable=False)
    created_at = Column(Integer, nullable=False)


class Combo(Base):
    """套餐：整包价（分）。组件、可替换关系、补差分列在 ComboSlot/SlotSubstitution。"""

    __tablename__ = "combos"

    code = Column(String(16), primary_key=True)
    name = Column(String(64), nullable=False)
    price = Column(Integer, nullable=False)  # 整包价，整数分
    active = Column(Boolean, nullable=False, default=True)


class ComboSlot(Base):
    """套餐组件槽位：如 主菜/配汤。default_dish_code 为该槽位默认菜。"""

    __tablename__ = "combo_slots"
    __table_args__ = (UniqueConstraint("combo_code", "slot_key"),)

    id = Column(Integer, primary_key=True)
    combo_code = Column(String(16), ForeignKey("combos.code"), nullable=False)
    slot_key = Column(String(16), nullable=False)  # main / soup ...
    name = Column(String(32), nullable=False)  # 展示名：主菜 / 配汤
    default_dish_code = Column(String(16), ForeignKey("menu_dishes.code"), nullable=False)
    sort = Column(Integer, nullable=False, default=0)


class SlotSubstitution(Base):
    """可替换关系：槽位默认菜可换成的菜 + 补差（整数分，可为 0）。"""

    __tablename__ = "slot_substitutions"
    __table_args__ = (UniqueConstraint("slot_id", "dish_code"),)

    id = Column(Integer, primary_key=True)
    slot_id = Column(Integer, ForeignKey("combo_slots.id"), nullable=False)
    dish_code = Column(String(16), ForeignKey("menu_dishes.code"), nullable=False)
    surcharge = Column(Integer, nullable=False)  # 补差，整数分


class Staff(Base):
    __tablename__ = "staff"

    id = Column(Integer, primary_key=True)
    username = Column(String(32), unique=True, nullable=False)
    password = Column(String(64), nullable=False)
    name = Column(String(32), nullable=False)
    role = Column(String(16), nullable=False)  # chef / runner / manager
    station = Column(String(16), nullable=True)  # 厨师所属工位


class DiningSession(Base):
    """桌次：标识一次实际用餐，不复用永久桌号。"""

    __tablename__ = "dining_sessions"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # 稳定桌次号，如 T-1001
    physical_table_no = Column(String(16), nullable=False)  # 物理桌号仅作记录
    status = Column(String(16), nullable=False, default="active")  # active/ended
    next_line_no = Column(Integer, nullable=False, default=1)
    created_at = Column(Integer, nullable=False)
    ended_at = Column(Integer, nullable=True)


class OrderRound(Base):
    """一轮：顾客一次确认生成一轮。"""

    __tablename__ = "order_rounds"
    __table_args__ = (UniqueConstraint("session_id", "round_no"),)

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_no = Column(Integer, nullable=False)
    dispatch_policy = Column(String(16), nullable=False, default="batch")  # batch/immediate
    status = Column(String(16), nullable=False, default="open")  # open/ended
    created_at = Column(Integer, nullable=False)
    ended_at = Column(Integer, nullable=True)


class OrderLine(Base):
    """点单行：稳定行号 + 菜品/规格快照。

    kind = dish（单点行）或 combo（套餐销售行）。套餐行 qty 恒为 1，
    其厨房菜品由 OrderLineComponent 承载（销售行与厨房菜品分开关联）。
    """

    __tablename__ = "order_lines"
    __table_args__ = (UniqueConstraint("session_id", "line_no"),)

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_id = Column(Integer, ForeignKey("order_rounds.id"), nullable=False)
    line_no = Column(Integer, nullable=False)  # 桌次内稳定编号，撤单后不复用
    kind = Column(String(8), nullable=False, default="dish")  # dish / combo
    dish_code = Column(String(16), nullable=False)  # 单点行为菜品码；套餐行为套餐码
    dish_name_snapshot = Column(String(64), nullable=False)
    spec_snapshot = Column(Text, nullable=False)  # JSON 快照
    spec_text = Column(String(128), nullable=False)
    unit_price = Column(Integer, nullable=False)  # 单点行：菜品单价；套餐行：整行价款
    qty = Column(Integer, nullable=False)  # 当前有效份数（改单减少后更新）
    original_qty = Column(Integer, nullable=False)
    remark = Column(String(256), nullable=False, default="")
    status = Column(String(24), nullable=False, default="draft")
    # draft / active / fully_served / cancelled
    # ---- 套餐行专用 ----
    sale_mode = Column(String(8), nullable=True)  # package 整包 / split 拆单
    combo_code = Column(String(16), nullable=True)
    accepted_total = Column(Integer, nullable=True)  # 当前有效价款（整数分，快照不随菜单变）
    quote_id = Column(Integer, ForeignKey("combo_quotes.id"), nullable=True)  # 最近接受的报价
    created_at = Column(Integer, nullable=False)


class OrderLineComponent(Base):
    """套餐销售行的组件（销售侧）：一个槽位某一代的菜。

    换菜不修改旧组件，而是把旧组件置为 swapped/cancelled 并新增一代（gen 递增），
    保留完整改单轨迹。unit_price/surcharge 为接受时快照，不追随最新菜单。
    """

    __tablename__ = "order_line_components"

    id = Column(Integer, primary_key=True)
    line_id = Column(Integer, ForeignKey("order_lines.id"), nullable=False)
    slot_key = Column(String(16), nullable=False)
    slot_name = Column(String(32), nullable=False)
    gen = Column(Integer, nullable=False)  # 该槽位第几代（换菜递增）
    dish_code = Column(String(16), nullable=False)
    dish_name_snapshot = Column(String(64), nullable=False)
    spec_snapshot = Column(Text, nullable=False)
    spec_text = Column(String(128), nullable=False)
    unit_price = Column(Integer, nullable=False)  # 单点价快照（分）
    surcharge = Column(Integer, nullable=False, default=0)  # 补差快照（分）
    status = Column(String(16), nullable=False, default="active")
    # active / swapped（被换菜换下）/ cancelled（撤组件取消）
    created_at = Column(Integer, nullable=False)


class ComboQuote(Base):
    """套餐报价单：固定菜单修订、菜品与口味；草稿不占料，接受时才原子预留。

    kind = new（新套餐单）/ swap（换菜重报价）/ remove（撤组件重报价）。
    整包价与拆单价在报价时一并算出供顾客对照；接受时新单选定销售方式，
    换菜/撤组件沿用销售行原方式。accepted_total 为接受时冻结的价款。
    """

    __tablename__ = "combo_quotes"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    line_id = Column(Integer, ForeignKey("order_lines.id"), nullable=True)  # 换菜/撤组件时关联行
    kind = Column(String(8), nullable=False)  # new / swap / remove
    combo_code = Column(String(16), nullable=False)
    combo_name = Column(String(64), nullable=False)
    qty = Column(Integer, nullable=False, default=1)  # 仅 new 可 >1（每份生成一个销售行）
    menu_revision = Column(Integer, nullable=False)  # 报价固定的菜单修订
    unit_package = Column(Integer, nullable=False)  # 单份整包价（分）
    unit_split = Column(Integer, nullable=False)  # 单份拆单价（分）
    package_total = Column(Integer, nullable=False)  # = unit_package * qty
    split_total = Column(Integer, nullable=False)  # = unit_split * qty
    components_snapshot = Column(Text, nullable=False)  # JSON：组件/菜品/口味/价快照
    sale_mode = Column(String(8), nullable=True)  # 接受时确定
    accepted_total = Column(Integer, nullable=True)  # 接受时冻结（分）
    status = Column(String(16), nullable=False, default="draft")
    # draft / accepted / superseded（被同更新报价取代）/ rejected
    created_at = Column(Integer, nullable=False)
    accepted_at = Column(Integer, nullable=True)


class OrderChange(Base):
    """改单记录：报价/接受/取消的审计轨迹，供顾客对照每次变化。"""

    __tablename__ = "order_changes"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    line_id = Column(Integer, ForeignKey("order_lines.id"), nullable=True)
    quote_id = Column(Integer, ForeignKey("combo_quotes.id"), nullable=True)
    kind = Column(String(32), nullable=False)
    # quote_created / quote_accepted / quote_rejected / component_cancelled
    summary = Column(String(256), nullable=False)
    price_before = Column(Integer, nullable=True)  # 分
    price_after = Column(Integer, nullable=True)  # 分
    actor = Column(String(32), nullable=False, default="customer")
    ts = Column(Integer, nullable=False)
    payload = Column(Text, nullable=False, default="{}")


class WorkItem(Base):
    """厨房工作项，一份一行；仅顾客确认后生成。"""

    __tablename__ = "work_items"

    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False)  # 稳定编号 WI-{line_no}-{seq}
    line_id = Column(Integer, ForeignKey("order_lines.id"), nullable=False)
    component_id = Column(Integer, ForeignKey("order_line_components.id"), nullable=True)
    # 套餐组件的工作项关联组件（销售行→组件→工作项）；单点行为 NULL 仍走 line_id
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_id = Column(Integer, ForeignKey("order_rounds.id"), nullable=False)
    station = Column(String(16), nullable=False)
    seq = Column(Integer, nullable=False)  # 该行内第几份
    # queued 待开做 / cooking 制作中 / ready 做好待传 / serving 传菜员已接手
    # / served 到桌 / cancelled 未开做退单释放 / disposal 转处置
    status = Column(String(16), nullable=False, default="queued")
    held = Column(Boolean, nullable=False, default=False)  # 齐套策略下暂存
    started_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    started_at = Column(Integer, nullable=True)
    cook_due_at = Column(Integer, nullable=True)  # 应做好时刻
    ready_at = Column(Integer, nullable=True)
    ready_deadline = Column(Integer, nullable=True)  # ready_at + max_wait
    handed_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    handed_at = Column(Integer, nullable=True)
    served_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    served_at = Column(Integer, nullable=True)


class DisposalTask(Base):
    """处置事项：开做后撤单 / 等待超限。耗用数不退回可售。"""

    __tablename__ = "disposal_tasks"

    id = Column(Integer, primary_key=True)
    work_item_id = Column(Integer, ForeignKey("work_items.id"), nullable=False)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    reason = Column(String(32), nullable=False)  # line_cancelled / wait_exceeded
    status = Column(String(16), nullable=False, default="open")  # open/confirmed
    created_at = Column(Integer, nullable=False)
    confirmed_at = Column(Integer, nullable=True)
    confirmed_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    note = Column(String(256), nullable=False, default="")


class EventLog(Base):
    __tablename__ = "event_log"

    id = Column(Integer, primary_key=True)
    ts = Column(Integer, nullable=False)
    session_id = Column(Integer, nullable=True)
    kind = Column(String(48), nullable=False)
    actor = Column(String(64), nullable=False, default="system")
    payload = Column(Text, nullable=False, default="{}")


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (PrimaryKeyConstraint("key", "scope"),)

    key = Column(String(96), nullable=False)
    scope = Column(String(64), nullable=False)  # staff id 或 customer:session:x
    status_code = Column(Integer, nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(Integer, nullable=False)


def build_engine():
    return create_engine(
        settings.database_url,
        pool_size=10,
        max_overflow=20,
        connect_args={"options": "-c statement_timeout=5000"},
    )


engine = build_engine()
