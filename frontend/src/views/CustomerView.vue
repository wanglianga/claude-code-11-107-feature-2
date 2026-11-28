<template>
  <div class="page">
    <div class="grid grid-2">
      <!-- 左：桌次与菜单 -->
      <div>
        <div class="card">
          <h3>① 开桌（每次用餐生成独立桌次号）</h3>
          <div class="row">
            <div style="flex:1">
              <label>物理桌号（仅记录，不作为桌次标识）</label>
              <input v-model="tableNo" style="width:100%" placeholder="如 A12" />
            </div>
            <button class="primary" @click="openSession">开新桌次</button>
          </div>
          <div v-if="session" style="margin-top:10px" class="kv">
            <span class="k">桌次号</span><b>{{ session.code }}</b>
            <span class="k">物理桌号</span><span>{{ session.physical_table_no }}</span>
            <span class="k">状态</span>
            <span><span class="badge" :class="session.status === 'active' ? 'b-cooking' : 'b-cancelled'">
              {{ session.status === 'active' ? '用餐中' : '已结束' }}</span></span>
          </div>
          <div style="margin-top:10px">
            <label>或切换到历史桌次</label>
            <select style="width:100%" @change="pickSession($event.target.value)">
              <option value="">— 选择桌次 —</option>
              <option v-for="s in sessions" :key="s.id" :value="s.id">
                {{ s.code }}（物理桌 {{ s.physical_table_no }} · {{ s.status }}）
              </option>
            </select>
          </div>
        </div>

        <div class="card" style="margin-top:16px">
          <h3>② 虚构菜单与可售份量</h3>
          <div class="grid" style="gap:10px">
            <div v-for="d in dishes" :key="d.code" class="menu-dish" :class="{ soldout: d.available <= 0 }">
              <div class="spread">
                <b>{{ d.name }} <span class="muted tiny">{{ d.code }} · {{ stationText(d.station) }}</span></b>
                <span class="mono">¥{{ (d.price / 100).toFixed(2) }}</span>
              </div>
              <div class="tiny muted">制作 {{ d.cook_seconds }} 秒｜做好后可等 {{ d.max_wait_seconds }} 秒｜
                可售 <b :style="d.available ? 'color:var(--green)' : 'color:var(--red)'">{{ d.available }}</b>
                / 共 {{ d.daily_total }}（预留 {{ d.reserved }}｜已耗 {{ d.consumed }}）
              </div>
              <div class="spec-box">
                <div v-for="(opts, key) in d.spec_options" :key="key" class="row" style="margin-bottom:6px">
                  <span class="tiny" style="width:48px">{{ key }}</span>
                  <label v-for="o in opts" :key="o" class="tiny" style="margin:0;display:flex;align-items:center;gap:3px">
                    <input type="radio" :name="d.code + key" :value="o" v-model="specDraft[d.code][key]" />
                    {{ o }}
                  </label>
                </div>
              </div>
              <div class="spread">
                <div class="qty-ctl">
                  <button @click="bump(d.code, -1)">−</button>
                  <span class="mono" style="width:24px;text-align:center">{{ cart[d.code]?.qty || 0 }}</span>
                  <button @click="bump(d.code, 1)" :disabled="d.available <= 0">＋</button>
                </div>
                <input v-model="remarks[d.code]" placeholder="备注（可选）" style="width:55%" />
                <button @click="addLine(d)" :disabled="!canAdd(d)">加入本轮</button>
              </div>
            </div>
          </div>
        </div>

        <!-- 套餐点单（报价确认制） -->
        <div class="card" style="margin-top:16px">
          <h3>⑤ 套餐点单 <span class="tiny muted">菜单修订 r{{ comboMenu.revision }}</span></h3>
          <p class="tiny muted">
            套餐先生成报价（草稿不占料），顾客确认整包或拆单后才预留份量并立即展开厨房工作项。
          </p>
          <div v-for="c in comboMenu.combos" :key="c.code" class="item-card" style="margin-bottom:10px">
            <div class="spread">
              <b>{{ c.name }} <span class="muted tiny">{{ c.code }}</span></b>
              <span class="mono">整包 ¥{{ fen(c.price) }}</span>
            </div>
            <div v-for="slot in c.slots" :key="slot.slot_key" class="spec-box" style="margin-top:8px">
              <div class="tiny" style="margin-bottom:4px"><b>{{ slot.name }}</b>（{{ slot.slot_key }}）</div>
              <label v-for="ch in slotChoices(slot)" :key="ch.code" class="tiny"
                     style="display:flex;align-items:center;gap:4px;margin-bottom:4px">
                <input type="radio" :name="c.code + slot.slot_key" :value="ch.code"
                       v-model="comboChoices[c.code][slot.slot_key]" />
                {{ ch.name }}（单点 ¥{{ fen(ch.price) }}<span v-if="ch.surcharge">，换菜补差 +¥{{ fen(ch.surcharge) }}</span>）
                <span class="muted" :style="ch.available ? '' : 'color:var(--red)'">可售 {{ ch.available }}</span>
              </label>
              <div v-if="comboChoices[c.code][slot.slot_key]" class="row" style="margin-top:2px">
                <template v-for="(opts, key) in dishSpecOptions(c, slot)" :key="key">
                  <span class="tiny" style="width:48px">{{ key }}</span>
                  <label v-for="o in opts" :key="o" class="tiny" style="margin:0 8px 0 0;display:flex;align-items:center;gap:3px">
                    <input type="radio" :name="c.code + slot.slot_key + key" :value="o"
                           v-model="comboSpecs[c.code][slot.slot_key][key]" />
                    {{ o }}
                  </label>
                </template>
              </div>
            </div>
            <div class="row" style="margin-top:8px">
              <label style="margin:0">份数</label>
              <input v-model.number="comboQty[c.code]" type="number" min="1" max="10" style="width:70px" />
              <button class="primary" @click="createComboQuote(c)">生成报价</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 右：购物车、确认与进度 -->
      <div>
        <div class="card">
          <h3>③ 本轮点单与顾客确认</h3>
          <p class="tiny muted">只有点“确认下单”后才生成厨房工作项；未确认前厨房屏看不到。</p>
          <div class="row">
            <label style="margin:0">出餐组织</label>
            <select v-model="policy">
              <option value="batch">齐套出餐（本轮全部做好再一次交接，少跑一轮）</option>
              <option value="immediate">分次出餐（快菜做好立即送，多跑一轮）</option>
            </select>
          </div>
          <table style="margin-top:10px">
            <thead><tr><th>菜/规格</th><th>份数</th><th>备注</th><th></th></tr></thead>
            <tbody>
              <tr v-for="(l, idx) in cartLines" :key="idx">
                <td><b>{{ l.dish_name }}</b><br /><span class="tiny muted">{{ l.spec_text }}</span></td>
                <td class="mono">{{ l.qty }}</td>
                <td class="tiny">{{ l.remark || '—' }}</td>
                <td><button class="ghost" @click="cartLines.splice(idx, 1)">移除</button></td>
              </tr>
              <tr v-if="!cartLines.length"><td colspan="4" class="muted">尚未加菜</td></tr>
            </tbody>
          </table>
          <div class="row" style="margin-top:12px">
            <button class="primary" :disabled="!canConfirm" @click="confirm">确认下单（生成厨房工作项）</button>
            <span class="tiny muted">确认即按份预留可售份量</span>
          </div>
        </div>

        <!-- 待确认报价 -->
        <div class="card" style="margin-top:16px" v-if="session">
          <h3>⑥ 待确认报价 <span class="pill-count" v-if="draftQuotes.length">{{ draftQuotes.length }}</span></h3>
          <p class="tiny muted">报价固定菜单修订、菜品与口味；菜单变更后旧报价失效需重新报价。接受时才预留份量。</p>
          <div v-for="q in draftQuotes" :key="q.id" class="item-card" style="margin-bottom:10px">
            <div class="spread">
              <b class="mono">{{ q.code }}</b>
              <span class="badge b-cooking">{{ quoteKindText(q.kind) }}</span>
              <span class="tiny muted">修订 r{{ q.menu_revision }}</span>
            </div>
            <div class="tiny" style="margin-top:4px">
              {{ q.combo_name }}<span v-if="q.kind === 'new'"> ×{{ q.qty }}</span>
              <span v-if="q.line_no">｜针对销售行 L{{ q.line_no }}</span>
            </div>
            <table style="margin-top:6px">
              <thead><tr><th>槽位</th><th>菜品/口味</th><th>单点价</th><th>补差</th></tr></thead>
              <tbody>
                <tr v-for="(cp, i) in q.components" :key="i">
                  <td class="tiny">{{ cp.slot_name }}</td>
                  <td class="tiny"><b>{{ cp.dish_name }}</b>（{{ cp.spec_text }}）</td>
                  <td class="mono tiny">¥{{ fen(cp.unit_price) }}</td>
                  <td class="mono tiny">{{ cp.surcharge ? '+' + fen(cp.surcharge) : '—' }}</td>
                </tr>
              </tbody>
            </table>
            <div class="grid grid-2" style="margin-top:8px;gap:8px">
              <div class="item-card" style="background:var(--green-soft)">
                <b class="tiny">整包 ¥{{ fen(q.package_total) }}</b>
                <div class="tiny muted">{{ q.consequences.package }}</div>
              </div>
              <div class="item-card" style="background:var(--blue-soft)">
                <b class="tiny">拆单 ¥{{ fen(q.split_total) }}</b>
                <div class="tiny muted">{{ q.consequences.split }}</div>
              </div>
            </div>
            <div v-if="q.kind === 'new'" class="row" style="margin-top:8px">
              <label style="margin:0">销售方式</label>
              <select v-model="acceptDraft[q.id].mode">
                <option value="package">整包（¥{{ fen(q.package_total) }}）</option>
                <option value="split">拆单（¥{{ fen(q.split_total) }}）</option>
              </select>
              <select v-model="acceptDraft[q.id].policy">
                <option value="batch">齐套出餐</option>
                <option value="immediate">分次出餐</option>
              </select>
            </div>
            <div v-else class="tiny muted" style="margin-top:6px">
              沿用销售行原销售方式（{{ q.line_no ? modeText(lineModeOf(q.line_id)) : '—' }}），接受后按该方式计价。
            </div>
            <div class="row" style="margin-top:8px">
              <button class="primary" @click="acceptQuote(q)">接受报价（原子预留份量）</button>
              <button class="ghost" @click="rejectQuote(q)">拒绝</button>
            </div>
          </div>
          <p v-if="!draftQuotes.length" class="muted tiny">暂无待确认报价；在⑤生成套餐报价，或在④对套餐行发起换菜/撤组件。</p>
          <div v-if="historyQuotes.length" style="margin-top:8px">
            <div class="tiny muted" style="margin-bottom:4px">报价历史：</div>
            <div v-for="q in historyQuotes" :key="q.id" class="tiny muted">
              <span class="mono">{{ q.code }}</span> {{ quoteKindText(q.kind) }}
              <span class="badge" :class="q.status === 'accepted' ? 'b-served' : 'b-cancelled'">
                {{ quoteStatusText(q.status) }}</span>
              <span v-if="q.accepted_total != null">成交 ¥{{ fen(q.accepted_total) }}（{{ modeText(q.sale_mode) }}）</span>
            </div>
          </div>
        </div>

        <div class="card" style="margin-top:16px" v-if="session">
          <h3>④ 本桌进度 <span class="pill-count" v-if="session.not_received_count">{{ session.not_received_count }}</span></h3>
          <p class="tiny muted">顾客尚未收到 {{ session.not_received_count }} 份（含转处置的份）。全部送达或处置确认完，本轮才结束。</p>
          <div v-for="r in session.rounds" :key="r.id" class="item-card" style="margin-bottom:10px">
            <div class="spread">
              <b>第 {{ r.round_no }} 轮</b>
              <span class="badge" :class="r.status === 'ended' ? 'b-served' : 'b-cooking'">
                {{ r.status === 'ended' ? '本轮结束' : '进行中' }}
              </span>
              <span class="tiny muted">{{ r.dispatch_policy === 'batch' ? '齐套' : '分次' }}</span>
            </div>
            <table style="margin-top:8px">
              <thead><tr><th>行号</th><th>菜（快照）</th><th>份</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                <template v-for="l in r.lines" :key="l.id">
                  <tr>
                    <td class="mono">L{{ l.line_no }}</td>
                    <td>
                      {{ l.dish_name }}
                      <span v-if="l.kind === 'combo'" class="badge b-serving">{{ modeText(l.sale_mode) }}</span>
                      <br /><span class="tiny muted">{{ l.spec_text }}</span>
                      <span v-if="l.remark" class="tiny">｜备注:{{ l.remark }}</span>
                      <div v-if="l.kind === 'combo'" class="tiny" style="margin-top:4px">
                        应收 <b class="mono">¥{{ fen(l.accepted_total) }}</b>
                      </div>
                    </td>
                    <td class="mono">{{ l.served_qty }}/{{ l.qty }}<span class="tiny muted">（原{{ l.original_qty }}）</span></td>
                    <td><span class="badge" :class="lineBadge(l)">{{ lineText(l) }}</span></td>
                    <td>
                      <button v-if="l.status === 'active'" class="ghost tiny" @click="tryCancel(l)">退单</button>
                      <button v-if="l.status === 'active' && l.kind === 'dish'" class="ghost tiny" @click="tryReduce(l)">减份</button>
                    </td>
                  </tr>
                  <tr v-if="l.kind === 'combo'">
                    <td></td>
                    <td colspan="4">
                      <div v-for="cp in l.components" :key="cp.id" class="tiny"
                           :style="cp.status === 'active' ? '' : 'opacity:.55;text-decoration:line-through'"
                           style="margin-bottom:4px">
                        <span class="badge" :class="cp.status === 'active' ? 'b-active' : 'b-cancelled'">
                          {{ cp.slot_name }}·第{{ cp.gen }}代</span>
                        {{ cp.dish_name }}（{{ cp.spec_text }}）
                        单点 ¥{{ fen(cp.unit_price) }}<span v-if="cp.surcharge">＋补差 ¥{{ fen(cp.surcharge) }}</span>
                        <span v-for="w in cp.items" :key="w.id" class="badge" :class="'b-' + w.status" style="margin-left:4px">
                          {{ w.code }} {{ itemText(w) }}</span>
                        <span v-if="cp.status !== 'active'">（{{ compStatusText(cp.status) }}）</span>
                      </div>
                      <div v-if="l.status === 'active'" class="row" style="margin-top:6px">
                        <button class="ghost tiny" @click="toggleSwap(l)">换菜（报价确认）</button>
                        <template v-if="l.sale_mode === 'package'">
                          <button v-for="cp in activeComponents(l)" :key="'rm' + cp.id" class="ghost tiny"
                                  @click="createRemoveQuote(l, cp)">撤{{ cp.slot_name }}（整包重报价）</button>
                        </template>
                        <template v-else>
                          <button v-for="cp in activeComponents(l)" :key="'cc' + cp.id" class="ghost tiny"
                                  @click="cancelComponent(l, cp)">取消{{ cp.slot_name }}（拆单独立取消）</button>
                        </template>
                      </div>
                      <!-- 换菜表单 -->
                      <div v-if="swapForms[l.id]?.open" class="item-card" style="margin-top:6px;background:var(--gray-soft)">
                        <div class="row">
                          <label style="margin:0">槽位</label>
                          <select v-model="swapForms[l.id].slot_key" @change="swapSlotChanged(l)">
                            <option v-for="cp in activeComponents(l)" :key="cp.slot_key" :value="cp.slot_key">
                              {{ cp.slot_name }}（当前：{{ cp.dish_name }}）
                            </option>
                          </select>
                          <label style="margin:0">换成</label>
                          <select v-model="swapForms[l.id].to_dish_code">
                            <option v-for="t in swapTargets(l)" :key="t.code" :value="t.code">
                              {{ t.name }}（单点 ¥{{ fen(t.price) }}<template v-if="t.surcharge">＋补差 ¥{{ fen(t.surcharge) }}</template>）
                            </option>
                          </select>
                        </div>
                        <div class="row" style="margin-top:6px" v-if="swapTargetDish(l)">
                          <template v-for="(opts, key) in swapTargetDish(l).spec_options" :key="key">
                            <span class="tiny" style="width:48px">{{ key }}</span>
                            <label v-for="o in opts" :key="o" class="tiny" style="margin:0 8px 0 0;display:flex;align-items:center;gap:3px">
                              <input type="radio" :name="'swap' + l.id + key" :value="o" v-model="swapForms[l.id].spec[key]" />
                              {{ o }}
                            </label>
                          </template>
                        </div>
                        <div class="row" style="margin-top:6px">
                          <button class="primary" @click="createSwapQuote(l)">生成换菜报价</button>
                          <button class="ghost" @click="swapForms[l.id].open = false">收起</button>
                        </div>
                      </div>
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
          </div>
          <div v-if="session.not_received_count" class="item-card" style="background:var(--red-soft);border-color:#fecaca">
            <b class="tiny">尚未收到的份：</b>
            <div v-for="i in session.not_received" :key="i.id" class="tiny" style="margin-top:4px">
              <span class="mono">{{ i.code }}</span> {{ i.dish_name }}（{{ i.spec_text }}）
              <span v-if="i.combo_name" class="badge b-serving">{{ i.combo_name }}·{{ i.slot_name }}</span>
              <span class="badge" :class="i.status === 'disposal' ? 'b-disposal' : 'b-' + i.status">
                {{ itemText(i) }}
              </span>
              <span v-if="i.handed_by">接手:{{ i.handed_by }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 改单记录 -->
    <div class="card" style="margin-top:16px" v-if="session">
      <h3>⑦ 改单记录（每次报价/接受/取消都可对照）</h3>
      <table>
        <thead><tr><th>时刻</th><th>类型</th><th>说明</th><th>价款变化</th><th>操作者</th></tr></thead>
        <tbody>
          <tr v-for="c in changes" :key="c.id">
            <td class="mono">{{ fmt(c.ts) }}</td>
            <td><span class="badge b-cooking">{{ changeKindText(c.kind) }}</span></td>
            <td class="tiny">{{ c.summary }}</td>
            <td class="mono tiny">
              <template v-if="c.price_before != null || c.price_after != null">
                {{ c.price_before != null ? '¥' + fen(c.price_before) : '—' }}
                → {{ c.price_after != null ? '¥' + fen(c.price_after) : '—' }}
              </template>
              <template v-else>—</template>
            </td>
            <td class="tiny">{{ c.actor }}</td>
          </tr>
          <tr v-if="!changes.length"><td colspan="5" class="muted tiny">暂无改单记录</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 销售厨房关系视图 -->
    <div class="card" style="margin-top:16px" v-if="session && relations">
      <h3>⑧ 销售厨房关系视图（销售行 → 组件 → 厨房工作项）</h3>
      <table>
        <thead><tr><th>销售行</th><th>方式</th><th>应收</th><th>组件（槽位/菜品/代际）</th><th>厨房工作项</th></tr></thead>
        <tbody>
          <tr v-for="l in relations.lines" :key="l.line_no">
            <td class="mono">L{{ l.line_no }}<br /><span class="tiny muted">{{ l.name }}</span></td>
            <td><span class="badge" :class="l.kind === 'combo' ? 'b-serving' : 'b-queued'">
              {{ l.kind === 'combo' ? modeText(l.sale_mode) : '单点' }}</span>
              <div class="tiny muted">{{ lineStatusText(l.status) }}</div></td>
            <td class="mono">¥{{ fen(l.accepted_total) }}</td>
            <td class="tiny">
              <template v-if="l.components.length">
                <div v-for="cp in l.components" :key="cp.id"
                     :style="cp.status === 'active' ? '' : 'opacity:.55;text-decoration:line-through'">
                  {{ cp.slot_name }}：{{ cp.dish_name }}（第{{ cp.gen }}代）
                  单点 ¥{{ fen(cp.unit_price) }}<span v-if="cp.surcharge">＋{{ fen(cp.surcharge) }}</span>
                  <span class="badge" :class="cp.status === 'active' ? 'b-active' : 'b-cancelled'">
                    {{ compStatusText(cp.status) }}</span>
                </div>
              </template>
              <span v-else class="muted">—</span>
            </td>
            <td class="tiny">
              <template v-if="l.components.length">
                <div v-for="cp in l.components" :key="'w' + cp.id">
                  <span v-for="w in cp.work_items" :key="w.id" class="badge" :class="'b-' + w.status"
                        style="margin:1px 3px">{{ w.code }} {{ wiText(w.status) }}</span>
                </div>
              </template>
              <span v-for="w in l.work_items" :key="w.id" class="badge" :class="'b-' + w.status"
                    style="margin:1px 3px">{{ w.code }} {{ wiText(w.status) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { api, uuidKey } from '../api/client'

const dishes = ref([])
const sessions = ref([])
const session = ref(null)
const tableNo = ref('A1')
const policy = ref('batch')
const cart = reactive({})
const remarks = reactive({})
const specDraft = reactive({})
const cartLines = ref([])

// 套餐与报价
const comboMenu = ref({ revision: 0, combos: [] })
const comboChoices = reactive({})
const comboSpecs = reactive({})
const comboQty = reactive({})
const quotes = ref([])
const acceptDraft = reactive({})
const changes = ref([])
const relations = ref(null)
const swapForms = reactive({})

const stationMap = { HOT: '热菜', STM: '蒸炖', CLD: '冷菜', STD: '标配' }
const stationText = (s) => stationMap[s] || s
const fen = (v) => (v / 100).toFixed(2)
const fmt = (sec) => sec == null ? '—'
  : `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`
const itemText = (i) => ({
  queued: '待开做', cooking: '制作中', ready: i.held ? '齐套暂存' : '待传',
  serving: '传菜中', served: '已到桌', cancelled: '已取消', disposal: '转处置',
}[i.status])
const wiText = (s) => ({
  queued: '待开做', cooking: '制作中', ready: '待传', serving: '传菜中',
  served: '已到桌', cancelled: '已作废', disposal: '转处置',
}[s] || s)
const lineText = (l) => ({
  active: `进行中（已到${l.served_qty}份）`, fully_served: '全部到桌', cancelled: '已取消', draft: '草稿',
}[l.status])
const lineStatusText = (s) => ({
  active: '进行中', fully_served: '全部到桌', cancelled: '已取消', draft: '草稿',
}[s] || s)
const lineBadge = (l) => l.status === 'fully_served' ? 'b-served' : l.status === 'cancelled' ? 'b-cancelled' : 'b-cooking'
const modeText = (m) => ({ package: '整包', split: '拆单' }[m] || m || '—')
const quoteKindText = (k) => ({ new: '新套餐单', swap: '换菜', remove: '撤组件' }[k] || k)
const quoteStatusText = (s) => ({
  draft: '待确认', accepted: '已接受', superseded: '已被取代', rejected: '已拒绝',
}[s] || s)
const compStatusText = (s) => ({ active: '有效', swapped: '已被换下', cancelled: '已取消' }[s] || s)
const changeKindText = (k) => ({
  quote_created: '报价', quote_accepted: '接受报价', quote_rejected: '拒绝报价',
  component_cancelled: '取消组件',
}[k] || k)

const canConfirm = computed(() => cartLines.value.length > 0 && session.value?.status === 'active')
const draftQuotes = computed(() => quotes.value.filter((q) => q.status === 'draft'))
const historyQuotes = computed(() => quotes.value.filter((q) => q.status !== 'draft'))

function canAdd(d) {
  return d.available > 0 && specDraft[d.code] && Object.keys(specDraft[d.code]).length === Object.keys(d.spec_options).length
}
const activeComponents = (l) => l.components.filter((c) => c.status === 'active')

async function loadDishes() {
  dishes.value = await api.get('/dishes')
  for (const d of dishes.value) {
    if (!specDraft[d.code]) {
      specDraft[d.code] = Object.fromEntries(
        Object.entries(d.spec_options).map(([k, v]) => [k, v[0]]),
      )
    }
    if (!cart[d.code]) cart[d.code] = { qty: 0 }
  }
}
async function loadSessions() {
  sessions.value = await api.get('/sessions')
  if (session.value) await refreshSession(session.value.id)
}
async function refreshSession(id) {
  session.value = await api.get(`/sessions/${id}`)
  await Promise.all([loadQuotes(id), loadChanges(id), loadRelations(id)])
}
async function loadQuotes(id) {
  quotes.value = await api.get(`/sessions/${id}/quotes`)
  for (const q of quotes.value) {
    if (!acceptDraft[q.id]) acceptDraft[q.id] = { mode: 'package', policy: 'batch' }
  }
}
async function loadChanges(id) {
  changes.value = await api.get(`/sessions/${id}/changes`)
}
async function loadRelations(id) {
  relations.value = await api.get(`/sessions/${id}/relations`)
}
async function loadCombos() {
  comboMenu.value = await api.get('/menu/combos')
  for (const c of comboMenu.value.combos) {
    if (!comboChoices[c.code]) {
      comboChoices[c.code] = Object.fromEntries(c.slots.map((s) => [s.slot_key, s.default_dish.code]))
    }
    if (!comboSpecs[c.code]) comboSpecs[c.code] = {}
    for (const s of c.slots) {
      if (!comboSpecs[c.code][s.slot_key]) {
        comboSpecs[c.code][s.slot_key] = Object.fromEntries(
          Object.entries(s.default_dish.spec_options).map(([k, v]) => [k, v[0]]),
        )
      }
    }
    if (!comboQty[c.code]) comboQty[c.code] = 1
  }
}
function pickSession(id) { if (id) refreshSession(Number(id)) }

async function openSession() {
  try {
    const s = await api.post('/sessions', { physical_table_no: tableNo.value })
    session.value = s
    cartLines.value = []
    window.$toast(`已开桌次 ${s.code}`)
    loadSessions()
  } catch (e) { window.$toast(e.message, 'err') }
}

function bump(code, delta) {
  const d = dishes.value.find((x) => x.code === code)
  if (!cart[code]) {
    cart[code] = { qty: 0 }
    specDraft[code] = Object.fromEntries(Object.entries(d.spec_options).map(([k, v]) => [k, v[0]]))
  }
  cart[code].qty = Math.max(0, Math.min(d.available, cart[code].qty + delta))
}
function addLine(d) {
  const spec = { ...specDraft[d.code] }
  const specText = Object.entries(spec).map(([k, v]) => `${k}:${v}`).join('；')
  cartLines.value.push({
    dish_code: d.code, dish_name: d.name, spec, spec_text,
    qty: cart[d.code].qty, remark: remarks[d.code] || '',
  })
  cart[d.code].qty = 0
  remarks[d.code] = ''
}

async function confirm() {
  try {
    const r = await api.post(
      `/sessions/${session.value.id}/confirm`,
      { dispatch_policy: policy.value, lines: cartLines.value },
      uuidKey(),
    )
    window.$toast(`第 ${r.round_no} 轮已确认，生成 ${r.lines.reduce((n, l) => n + l.qty, 0)} 个厨房工作项`)
    cartLines.value = []
    await Promise.all([loadDishes(), refreshSession(session.value.id), loadSessions()])
  } catch (e) { window.$toast(e.message, 'err') }
}

async function tryCancel(l) {
  if (!confirm(`确认退掉 L${l.line_no} 整行？仅当所有份都未开做时可退并释放预留。`)) return
  try {
    await api.post(`/lines/${l.id}/cancel`, {}, uuidKey())
    window.$toast('退单成功，预留份量已释放')
    await Promise.all([loadDishes(), refreshSession(session.value.id)])
  } catch (e) { window.$toast(e.message, 'err') }
}
async function tryReduce(l) {
  const q = Number(prompt(`L${l.line_no} 当前 ${l.qty} 份，改为多少份？（只能减且未开做的尾份）`, l.qty - 1))
  if (!q || q >= l.qty) return
  try {
    await api.patch(`/lines/${l.id}`, { qty: q })
    window.$toast('减份成功')
    await Promise.all([loadDishes(), refreshSession(session.value.id)])
  } catch (e) { window.$toast(e.message, 'err') }
}

// ---------------- 套餐报价 ----------------

function slotChoices(slot) {
  return [
    { ...slot.default_dish, surcharge: 0 },
    ...slot.substitutions.map((s) => ({ ...s.dish, surcharge: s.surcharge })),
  ]
}
function dishSpecOptions(combo, slot) {
  const code = comboChoices[combo.code]?.[slot.slot_key]
  const ch = slotChoices(slot).find((x) => x.code === code)
  return ch ? ch.spec_options : {}
}

async function createComboQuote(c) {
  if (!session.value || session.value.status !== 'active') {
    return window.$toast('请先开一个用餐中的桌次', 'err')
  }
  try {
    const choices = c.slots.map((s) => ({
      slot_key: s.slot_key,
      dish_code: comboChoices[c.code][s.slot_key],
      spec: { ...comboSpecs[c.code][s.slot_key] },
    }))
    const q = await api.post(`/sessions/${session.value.id}/combo-quotes`, {
      combo_code: c.code, qty: comboQty[c.code] || 1, choices,
    })
    window.$toast(`报价 ${q.code} 已生成：整包 ¥${fen(q.package_total)} / 拆单 ¥${fen(q.split_total)}，请在⑥确认`)
    await loadQuotes(session.value.id)
  } catch (e) { window.$toast(e.message, 'err') }
}

async function acceptQuote(q) {
  try {
    const body = q.kind === 'new'
      ? { sale_mode: acceptDraft[q.id].mode, dispatch_policy: acceptDraft[q.id].policy }
      : {}
    const r = await api.post(`/quotes/${q.id}/accept`, body, uuidKey())
    window.$toast(`报价 ${q.code} 已接受：应收 ¥${fen(r.accepted_total)}，厨房工作项已展开`)
    await Promise.all([loadDishes(), refreshSession(session.value.id), loadCombos()])
  } catch (e) {
    window.$toast(e.message, 'err')
    await loadQuotes(session.value.id)
  }
}
async function rejectQuote(q) {
  try {
    await api.post(`/quotes/${q.id}/reject`, {})
    window.$toast(`报价 ${q.code} 已拒绝`)
    await loadQuotes(session.value.id)
  } catch (e) { window.$toast(e.message, 'err') }
}

// ---------------- 换菜 / 撤组件 ----------------

function comboOf(line) {
  return comboMenu.value.combos.find((c) => c.code === line.combo_code)
}
function toggleSwap(l) {
  if (!swapForms[l.id]) swapForms[l.id] = { open: false, slot_key: '', to_dish_code: '', spec: {} }
  const f = swapForms[l.id]
  f.open = !f.open
  if (f.open) {
    const first = activeComponents(l)[0]
    f.slot_key = first?.slot_key || ''
    const targets = swapTargets(l)
    f.to_dish_code = targets[0]?.code || ''
    initSwapSpec(l)
  }
}
function swapSlotChanged(l) {
  const targets = swapTargets(l)
  swapForms[l.id].to_dish_code = targets[0]?.code || ''
  initSwapSpec(l)
}
function swapTargets(l) {
  const combo = comboOf(l)
  if (!combo) return []
  const slot = combo.slots.find((s) => s.slot_key === swapForms[l.id].slot_key)
  if (!slot) return []
  const cur = activeComponents(l).find((c) => c.slot_key === slot.slot_key)
  return slotChoices(slot).filter((ch) => ch.code !== cur?.dish_code)
}
function swapTargetDish(l) {
  const targets = swapTargets(l)
  return targets.find((t) => t.code === swapForms[l.id]?.to_dish_code)
}
function initSwapSpec(l) {
  const t = swapTargetDish(l)
  swapForms[l.id].spec = t
    ? Object.fromEntries(Object.entries(t.spec_options).map(([k, v]) => [k, v[0]]))
    : {}
}
async function createSwapQuote(l) {
  const f = swapForms[l.id]
  try {
    const q = await api.post(`/lines/${l.id}/swap-quotes`, {
      slot_key: f.slot_key, to_dish_code: f.to_dish_code, spec: { ...f.spec },
    })
    window.$toast(`换菜报价 ${q.code} 已生成：整包 ¥${fen(q.package_total)} / 拆单 ¥${fen(q.split_total)}，请在⑥确认`)
    f.open = false
    await loadQuotes(session.value.id)
  } catch (e) { window.$toast(e.message, 'err') }
}
async function createRemoveQuote(l, cp) {
  if (!confirm(`整包撤下「${cp.slot_name}」需为剩余组件重新报价并再次确认（不是简单减单点价）。继续？`)) return
  try {
    const q = await api.post(`/lines/${l.id}/remove-quotes`, { slot_key: cp.slot_key })
    window.$toast(`撤组件报价 ${q.code} 已生成：剩余重报价 ¥${fen(q.package_total)}，请在⑥确认`)
    await loadQuotes(session.value.id)
  } catch (e) { window.$toast(e.message, 'err') }
}
async function cancelComponent(l, cp) {
  if (!confirm(`拆单行可独立取消未开做组件「${cp.dish_name}」，行价款将按剩余组件单点价重算。继续？`)) return
  try {
    const r = await api.post(`/components/${cp.id}/cancel`, {}, uuidKey())
    window.$toast(`组件已取消，行价款变为 ¥${fen(r.accepted_total)}`)
    await Promise.all([loadDishes(), refreshSession(session.value.id)])
  } catch (e) { window.$toast(e.message, 'err') }
}
function lineModeOf(lineId) {
  for (const r of session.value?.rounds || []) {
    const l = r.lines.find((x) => x.id === lineId)
    if (l) return l.sale_mode
  }
  return null
}

onMounted(async () => {
  await Promise.all([loadDishes(), loadSessions(), loadCombos()])
  setInterval(() => {
    if (session.value) refreshSession(session.value.id)
    loadDishes()
    loadCombos()
  }, 4000)
})
</script>
