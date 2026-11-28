# 堂食点单与出餐协作平台（含套餐报价确认制换菜）

围绕**同一次用餐（桌次）**协作的三屏系统：顾客确认页、厨房屏、传菜屏，外加一个可推进模拟时钟的厨房模拟器/管理台。
本迭代在单点流程之上新增**套餐销售**：套餐报价确认制换菜、整包/拆单两种销售方式、菜单修订与改单审计。
技术栈：**Vue 3 + Vite（前端） · FastAPI + SQLAlchemy 2（后端） · PostgreSQL 18（数据）**。所有菜单、员工、时间规则均为虚构资料。所有金额为**整数分**，无额外税费优惠。

---

## 1. 它解决了什么问题

### 1.1 套餐换菜与报价确认（本迭代主题）

顾客把套餐里的 B 换成 C，服务员要能解释价钱怎么变，厨房只能做顾客最终接受的菜：

- **菜单不只是一个套餐名**：套餐（`combos`）保留组件槽位（`combo_slots`）、可替换关系与补差（`slot_substitutions`）、每道菜的单点价（`menu_dishes.price`）。
- **换菜须经过套餐报价确认**：报价单（`combo_quotes`）固定**菜单修订、菜品与口味**；草稿不占料；接受时全部组件核验并**原子预留**，任一组件不足（如 C 售罄）**整次失败**；已接受价款是快照，**不追随最新菜单**。
- **两种销售方式在同一需求下对照价格与后果**（题面数字：A 单点 20 元、B 15 元、C 25 元，A+B 套餐 30 元，B 换 C 补 10 元）：

| 方式 | A+C 价格 | 构成 | 后果 |
| --- | --- | --- | --- |
| 整包 `package` | **40 元**（4000 分） | 套餐价 3000 + 补差 1000 | 保留套餐优惠；任何换菜/撤组件都须**整包重新报价并再次确认** |
| 拆单 `split` | **45 元**（4500 分） | 单点价 2000 + 2500 | 无套餐优惠；**未开做的组件可独立取消**（行价款按剩余组件单点价重算） |

- **整包确认后单撤 C**：为剩余 A **重新报价**（A 单点 2000 分）并再次确认，**不能**从 4000 直接减 2500（1500 是错误答案，因为 40 元是套餐优惠价而非单点加总）。拆单撤未开做 C 则直接取消：4500 − 2500 = 2000 分。
- **已开做的菜**：任何销售方式下都走**处置**（`swap_replaced` 处置事项，耗用不回库、顾客可见）；报价变化**不能**使其回到未做。
- **销售行与厨房菜品分开关联**：销售行（`order_lines`，套餐整行价款）→ 组件（`order_line_components`，槽位/菜品/口味/单点价/补差快照，换菜产生新一代）→ 厨房工作项（`work_items`）。

### 1.2 厨房任务生成边界（决策记录）

题目要求在两个候选边界中选定一个：

| 边界 | 优点 | 代价 |
| --- | --- | --- |
| **接受报价立即展开全部固定工作项（本系统选定）** | 厨房即刻看清具体任务与剩余组件；领取/开做只锁工作项行，并发模型与单点流程完全一致 | 未开做反复换菜会作废更多任务 |
| 保存不可变配方、到工位领取才展开 | 少建取消项 | 每次并发领取/换菜/撤单都须原子核对配方修订与已生成数，领取路径复杂 |

**选定：接受报价立即展开。** 两种边界都在顾客确认时预留份量，这一点本系统同样满足（接受报价即预留）。
用题面场景核对账面：**10 份两组件套餐已接受、无人开做、其中 5 份 B 换 C** —— 立即展开先建 **20** 项，换菜**作废 5 个 B**、**再加 5 个 C**，累计创建 **25** 项、有效 **20** 项（领取时展开则只建最终 20 项，但现场要多查配方和数量）。该账面由 `test_ten_combos_five_swaps_immediate_expansion_counts` 自动化断言。

**并发规则**：领 B 与换 C 同时提交，只能有一个有效结果 —— 工作项行锁下，若厨房先领到 B（开做），换菜仍确认但 B 转处置（不能回到未做）；若换菜先接受，B 未开项作废、厨房再领 B 得 409。同一份菜绝不会既做 B 又做 C。

### 1.3 单点流程（基线能力，保持不变）

- **桌次 ≠ 永久桌号**：每次开桌生成独立桌次号 `T-1001…`（数据库序列发号，并发开桌不重号），物理桌号仅作记录。
- **顾客确认才产生厨房工作项**；点单行稳定快照（行号不复用、菜名/规格/单价快照）。
- **份量两段式**：下单**预留**，开做转**实际耗用**；只有未开做的退单释放预留，已耗用永不回库。
- **三段确认**：做好（厨师）→ 待传 → 接手/到桌（传菜员），份级追踪、责任到人。
- **出餐批次**：`batch` 齐套 / `immediate` 分次；成品超过“做好后允许等待秒数”在时钟推进时强制转处置。
- **轮次结束条件**：该轮所有工作项已送达，或取消/处置事项全部确认完；结账关桌须所有轮次结束。

### 虚构菜单（时间单位＝模拟秒，价格单位＝分）

| 代码 | 菜名 | 工位 | 制作 | 做好后可等 | 日总量 | 单点价 |
| --- | --- | --- | --- | --- | --- | --- |
| XH01 | 星焰小炒皇 | HOT 热菜 | 480 | 600 | 3 | 4800 |
| JD02 | 翡翠水晶饺 | STM 蒸炖 | 120 | 600 | 5 | 2600 |
| TL03 | 铁板黑椒牛柳 | HOT 热菜 | 420 | 480 | 2 | 6800 |
| SH04 | 山泉老火汤 | STM 蒸炖 | 600 | 900 | 4 | 3200 |
| BG05 | 冰霜鲜果杯 | CLD 冷菜 | 60 | 300 | 6 | 1800 |
| DH06 | 招牌手作豆花 | CLD 冷菜 | 90 | 240 | 4 | 1500 |
| **PA01** | 香煎鸡腿排（题面 A） | HOT 热菜 | 300 | 600 | 20 | **2000** |
| **PB01** | 奶油蘑菇汤（题面 B） | STM 蒸炖 | 120 | 600 | 20 | **1500** |
| **PC01** | 黑松露薯泥（题面 C） | CLD 冷菜 | 90 | 300 | 8 | **2500** |

**套餐 MB01「午间轻食套餐」整包 3000 分**：主菜＝PA01（不可换），配汤＝PB01（可换 PC01，补差 +1000 分）。
由此：A+C 整包 3000+1000=**4000**，拆单 2000+2500=**4500**；整包撤 C 后剩余 A 重报价 **2000**（不是 1500）。

---

## 2. 目录结构

```
107-feature-2/
├── docker-compose.yml          # 一键启动 db + backend + frontend
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py             # FastAPI 路由（单点 + 套餐报价 + 菜单管理）
│   │   ├── models.py           # SQLAlchemy 模型（含套餐/组件/报价/菜单修订/改单记录）
│   │   ├── services/domain.py  # 单点核心状态机、预留耗用、齐套、超时处置、幂等
│   │   ├── services/combo.py   # 套餐报价/接受/换菜/撤组件/原子预留/菜单修订
│   │   ├── clock.py seed.py security.py serializers.py schemas.py ...
│   └── tests/
│       ├── conftest.py
│       ├── test_scenarios.py   # 14 个基线场景测试（五类冲突 + 两条出餐路径）
│       ├── test_combo.py       # 19 个套餐报价/换菜/并发/审计场景测试
│       └── e2e_smoke.py        # 在线服务端到端冒烟（含套餐链路）
└── frontend/
    ├── Dockerfile nginx.conf
    └── src/views/              # 顾客/厨房/传菜/管理/登录 五个视图
```

---

## 3. 一键启动（Docker Compose）

```bash
cd /workspace/107-feature-2
docker compose up --build
```

- 前端（顾客/厨房/传菜/管理四屏）：http://localhost:8080
- 后端 API：http://localhost:8000
- 后端启动时自动建表并写入虚构菜单（含套餐 MB01 与 A/B/C）与员工种子，无需手动迁移。

> 当前隔离容器未安装 Docker 守护进程，故 Compose 配置作为交付物提供；下方第 4 节给出在预装运行时上的等价本地启动方式，且已实际验证。

---

## 4. 本地开发启动（使用容器预装运行时，已验证）

### 4.1 准备数据库

```bash
PGPASSWORD=ccdev psql -h 127.0.0.1 -U ccdev -d postgres \
  -c "CREATE DATABASE dining_platform OWNER ccdev;"
```

### 4.2 后端

```bash
cd /workspace/107-feature-2/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# 首次启动自动建表 + 种子；API 文档见 http://127.0.0.1:8000/docs
```

### 4.3 前端

```bash
cd /workspace/107-feature-2/frontend
npm install --cache ./.npm-cache      # 若 ~/.npm 缓存有权限问题，指定项目内缓存
npm run dev                            # http://127.0.0.1:5173 ，/api 自动代理到 8000
```

---

## 5. 测试账号（密码统一 `123456`，虚构）

| 账号 | 姓名 | 角色 | 工位/权限 |
| --- | --- | --- | --- |
| `chef_hot` / `chef_hot2` | 贺灶 / 侯焱 | 厨师 | HOT 热菜（同工位两人，用于验证换人不重复开工） |
| `chef_stm` | 沈蒸 | 厨师 | STM 蒸炖 |
| `chef_cld` | 梁凉 | 厨师 | CLD 冷菜 |
| `runner_a` / `runner_b` | 阮传 / 饶达 | 传菜员 | 全工位接手/送达（两人用于争同一份） |
| `manager` | 管掌柜 | 值班经理 | 撤行、处置确认、关桌、**菜单管理（改价/补差→新修订）** |

顾客页无需登录；员工接口凭登录令牌访问，路由按角色拦截。

---

## 6. 手动验证方式（建议路径）

### 6.1 套餐报价确认制换菜（本迭代）

1. 顾客页开桌次 → ⑤ 套餐点单选「午间轻食套餐」：主菜 PA01、配汤换成 PC01（补差 +10 元）→ **生成报价**。
2. ⑥ 待确认报价中对照：**整包 ¥40.00（保留优惠，改单须整包重确认）** vs **拆单 ¥45.00（未开做组件可独立取消）**；观察菜单可售份数**未变**（草稿不占料）。
3. 选「整包」接受：可售立即预留；④ 出现套餐销售行（应收 ¥40.00、两个组件各一个工作项）；⑧ 销售厨房关系视图可见 行→组件→工作项。
4. 对该行点「换菜」C→B 生成报价（整包 ¥30.00）→ ⑥ 接受：旧 C 未开项作废、新 B 只生成一份；⑦ 改单记录出现 4000→3000 分。
5. 整包撤组件：对配汤点「撤配汤」→ 报价为剩余 A **¥20.00**（不是 40−25=15）→ 接受后行应收 ¥20.00。
6. 拆单验证：另开一桌同套餐选「拆单」接受（¥45.00）→ ④ 对组件点「取消配汤」→ 直接取消，行应收变 ¥20.00。
7. 厨房屏用 `chef_stm` 对 B 点**开做**后，顾客再换 C：B 转**处置**（顾客页“尚未收到”可见、管理台处置事项可确认），C 正常生成；处置的 B 永不回到未做。
8. 管理台「菜单管理」把 B→C 补差改为 1500 分：修订 r+1 → 此前生成的换菜草稿报价接受时返回 409（需重新报价）；新报价整包变为 ¥45.00；已接受行价款不变。

### 6.2 单点流程（基线）

1. 顾客页开桌次 → 加菜选规格/备注 → 选“齐套”或“分次”→ **确认下单**，观察菜单可售份数立即减少（预留）。
2. 分别用 `chef_hot`、`chef_stm` 登录厨房屏，对本工位工作项点**开做**（预留转耗用）；用 `chef_cld` 尝试操作热菜项，应被 403 拒绝。
3. 管理台点“+2 分钟”推进时钟：快菜自动做好；齐套策略下显示“齐套暂存”，分次策略下传菜屏立即可接手。
4. 再推进到第 8 分钟：齐套策略两份同时放行。传菜员逐份**接手**→**确认到桌**；两个浏览器抢同一份只有一人成功。
5. 让一份成品停留超过其“做好后可等秒数”再推进时钟：自动出现 `wait_exceeded` 处置事项，经理确认后轮次方可结束。
6. 全部轮次结束后，经理在管理台**关桌结账**；对已关桌桌次重传接手/送达回执，应被拒绝或幂等忽略。

### 自动化验证（已实际执行）

```bash
cd /workspace/107-feature-2/backend
# 场景测试：自动创建并使用独立库 dining_test
.venv/bin/python -m pytest tests/ -v
# 在线端到端冒烟：先起一个指向独立库 dining_e2e 的实例（端口 8001），再运行
DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/dining_e2e \
  .venv/bin/uvicorn app.main:app --port 8001 &
BASE=http://127.0.0.1:8001 .venv/bin/python tests/e2e_smoke.py
```

本工作区实际执行结论：

- `pytest tests/` → **33 passed**（基线 14 + 套餐 19），连续多次全量运行稳定通过；
- `tests/e2e_smoke.py` 对独立实例 → **ALL PASS（21 项断言，含套餐报价-换菜-撤组件链路）**；
- 前端 `npm run build` → 构建成功，Vite 对全部 5 个视图模块转译返回 200；
- 经 Vite 代理的实际调用链联调：报价 → 拆单接受 4500 → 独立取消 C → 行价款 2000，厨房屏同步显示套餐组件标识。

### 套餐场景测试对照表（test_combo.py）

| 检验点 | 测试 | 核对点 |
| --- | --- | --- |
| 两种销售方式同需求对照 | `test_quote_shows_package_and_split_prices_and_reserves_nothing` | A+C 整包 4000/拆单 4500；A+B 3000/3500；草稿不占料 |
| 接受计价 | `test_accept_package_and_split_totals` | 整包 4000、拆单 4500；新单必须选定销售方式 |
| 整包换菜重确认 | `test_package_swap_requotes_whole_package` | 3000→4000；旧 B 未开项作废、C 只一份；改单记录价款变化 |
| 整包撤 C 重报价 | `test_package_remove_c_requotes_remaining_a_not_simple_subtraction` | 剩余 A 报 2000 ≠ 4000−2500 |
| 拆单独立取消 | `test_split_cancel_unstarted_component_independently`、`test_package_line_cannot_direct_cancel_component` | 拆单 4500→2000；整包直接取消被 409 |
| 生成边界账面 | `test_ten_combos_five_swaps_immediate_expansion_counts` | 10 份先 20 项，作废 5B 加 5C，累计 25 有效 20 |
| 领 B 与换 C 并发 | `test_start_then_swap_disposes_started_b`、`test_swap_then_start_is_rejected`、`test_start_and_swap_race_single_valid_outcome` | 两种时序分别断言；真实双线程并发终态唯一有效 |
| 循环换菜 | `test_circular_swaps_create_and_void_each_generation` | B→C→B→C 每代作废/新建，编号不复用，价款 4000→3000→4000 |
| 补差变化 | `test_surcharge_change_expires_draft_but_not_accepted` | 旧草稿 409 需重报；新报价 4500；已接受行不变 |
| 已接受价不随菜单 | `test_accepted_price_immune_to_menu_price_change` | A 涨价后行仍 3000；新拆单报价用新价 |
| 重复接受 | `test_duplicate_accept_idempotent` | 幂等键重放同结果；无键重复 409；预留不重复 |
| C 售罄 | `test_c_sold_out_fails_whole_accept` | 换菜/新单接受整次失败，旧组件与预留不动 |
| 开做后换回 | `test_swap_back_after_started_never_revives_disposed_item` | 已开 B 转处置不复活；新 B 另起一代 |
| 组件状态漂移 | `test_swap_quote_stale_after_other_change` | 期间发生其他改单 → 接受 409；同行草稿相互取代 |
| 并发抢最后一份 C | `test_concurrent_accepts_compete_for_last_c` | 两桌含 C 报价并发接受，恰好一桌成功不超卖 |
| 同一报价并发接受 | `test_concurrent_accept_same_quote_only_one_wins` | 双击/重试风暴只生效一次，工作项不重复展开 |

基线 14 个测试（五类冲突 + 齐套/分次两条路径 + 行号稳定 + 齐套死锁回归）全部保留并通过，详见 `test_scenarios.py`。

---

## 7. 主要 API 一览

### 套餐与报价（本迭代新增）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/menu/combos` | 套餐菜单：组件槽位、可替换关系、补差、单点价、当前菜单修订 |
| POST | `/api/sessions/{id}/combo-quotes` | 新套餐报价（草稿不占料；同时给出整包/拆单价与后果说明） |
| GET | `/api/sessions/{id}/quotes`、`/api/quotes/{id}` | 报价列表/详情 |
| POST | `/api/quotes/{id}/accept` | 接受报价：核验全部组件并原子预留，任一不足整次失败；新单须选定 `sale_mode`；支持 `Idempotency-Key` |
| POST | `/api/quotes/{id}/reject` | 顾客拒绝草稿报价 |
| POST | `/api/lines/{id}/swap-quotes` | 换菜报价（整行按当前菜单重报价） |
| POST | `/api/lines/{id}/remove-quotes` | 撤组件报价（整包必须经此重确认；剩余组件重新报价而非简单减单点价） |
| POST | `/api/components/{id}/cancel` | 拆单行未开做组件独立取消（整包行 409） |
| GET | `/api/sessions/{id}/changes` | 改单记录（报价/接受/取消，价款前后对照） |
| GET | `/api/sessions/{id}/relations` | 销售厨房关系视图（销售行→组件→工作项） |
| PATCH | `/api/menu/dishes/{code}` | 经理改单点价/日总量 → 新菜单修订 |
| PATCH | `/api/menu/substitutions/{id}` | 经理改补差 → 新菜单修订（旧草稿报价随之失效） |

### 单点与出餐（基线）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/auth/login` | 员工登录发令牌 |
| GET/POST | `/api/clock`、`/api/clock/advance` | 读取/推进模拟时钟（推进时自动做好 + 超时处置） |
| GET | `/api/dishes` | 菜单与实时可售/预留/耗用 |
| POST | `/api/sessions` | 开桌次（序列发号，并发安全） |
| POST | `/api/sessions/{id}/confirm` | 顾客确认→预留+生成工作项（支持 `Idempotency-Key`） |
| POST/PATCH | `/api/lines/{id}/cancel`、`/api/lines/{id}` | 未开做退单 / 减份改单（套餐行减份 422，须走报价流程） |
| POST | `/api/lines/{id}/withdraw` | 经理撤行（已开做转处置） |
| GET/POST | `/api/kitchen/board`、`/api/kitchen/start`、`/api/kitchen/complete` | 本工位厨房屏与开做/做好 |
| GET/POST | `/api/runner/board`、`/api/runner/handover`、`/api/runner/serve` | 传菜屏与份级接手/送达 |
| GET/POST | `/api/disposals`、`/api/disposals/{id}/confirm` | 处置事项与经理确认 |
| GET | `/api/events` | 全量事件流（审计） |
| POST | `/api/sessions/{id}/close` | 全部轮次结束后关桌结账 |

写操作均接受可选 `Idempotency-Key` 请求头；服务端对工作项状态机再做一次去重，双保险保证重传不产生重复效果。

---

## 8. 关键不变量（实现与测试共同保证）

1. 报价固定菜单修订、菜品与口味；菜单变更 → 旧草稿报价 409，已接受价款不变。
2. 草稿不占料；接受时全部组件核验并原子预留；任一组件不足整次失败，无副作用。
3. 换菜/撤组件必须经报价确认；整包改单整包重确认；拆单未开做组件可独立取消。
4. 撤组件按剩余内容重新报价（整包撤 C 后 A 报 2000 分），禁止从整包价直接减单点价。
5. 已开做的菜只走处置（耗用不回库、顾客可见），报价变化不能使其回到未做。
6. 同一份菜只能有一个有效结果：领 B 与换 C 并发，B 要么被领取（后转处置）要么被作废，C 只生成一份。
7. 销售行（价款）与厨房菜品（组件→工作项）分开关联；每次变化都有改单记录可对照。
