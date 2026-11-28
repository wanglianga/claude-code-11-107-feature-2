<template>
  <div class="page">
    <div class="grid grid-2">
      <!-- 模拟器 -->
      <div class="card">
        <h3>⏱️ 厨房模拟器 · 可推进时钟</h3>
        <div class="kv">
          <span class="k">当前模拟时刻</span><b class="mono">{{ fmt(clock) }}</b>
        </div>
        <p class="tiny muted" style="margin:8px 0">
          推进时钟后系统自动：① 到时的制作中菜品转为“做好”；② 超过菜单等待时长的成品强制转处置。
        </p>
        <div class="row">
          <button v-for="s in presets" :key="s.v" @click="advance(s.v)">+{{ s.label }}</button>
          <div class="row">
            <input v-model.number="customSec" type="number" min="1" max="7200" style="width:110px" placeholder="自定义秒" />
            <button class="primary" @click="advance(customSec)">推进</button>
          </div>
        </div>
        <div v-if="lastTick" class="item-card" style="margin-top:12px;background:var(--gray-soft)">
          <div class="tiny">上次推进结果：时刻 {{ fmt(lastTick.now) }}</div>
          <div class="tiny">自动做好：{{ lastTick.auto_ready.join('、') || '无' }}</div>
          <div class="tiny">超时转处置工作项 ID：{{ lastTick.timeout_disposal_item_ids.join('、') || '无' }}</div>
        </div>
      </div>

      <!-- 处置事项 -->
      <div class="card">
        <h3>🧯 处置事项 <span class="pill-count">{{ openDisposals.length }}</span></h3>
        <p class="tiny muted">开做后撤行、或成品等待超限都会生成处置事项；耗用数不会加回可售。全部确认完轮次才能结束。</p>
        <table>
          <thead><tr><th>事项</th><th>桌次</th><th>原因</th><th>状态</th><th></th></tr></thead>
          <tbody>
            <tr v-for="t in disposals" :key="t.id">
              <td class="mono">{{ t.work_item_code }}<br /><span class="tiny muted">L{{ t.line_no }}</span></td>
              <td>{{ t.session_code }}</td>
              <td>
                <span class="badge" :class="t.reason === 'wait_exceeded' ? 'b-disposal' : 'b-cooking'">
                  {{ t.reason === 'wait_exceeded' ? '等待超限' : '开做后撤行' }}
                </span>
                <div class="tiny muted">{{ t.note }}</div>
              </td>
              <td><span class="badge" :class="t.status === 'open' ? 'b-disposal' : 'b-served'">
                {{ t.status === 'open' ? '待确认' : '已确认' }}</span></td>
              <td>
                <button v-if="t.status === 'open'" class="red" @click="confirmDisposal(t)">确认处置</button>
                <span v-else class="tiny muted">{{ t.confirmed_by }} {{ fmt(t.confirmed_at) }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!disposals.length" class="muted tiny">暂无处置事项</p>
      </div>
    </div>

    <!-- 菜单管理：变更即产生新菜单修订，旧草稿报价随之失效 -->
    <div class="card" style="margin-top:16px">
      <h3>📋 菜单管理 <span class="tiny muted">当前菜单修订 r{{ menu.revision }}（每次保存 +1，已接受价款不受影响）</span></h3>
      <div class="grid grid-2">
        <div>
          <h4 class="tiny" style="margin:4px 0">单点菜价 / 日总量（整数分）</h4>
          <table>
            <thead><tr><th>菜品</th><th>单价（分）</th><th>日总量</th><th>可售</th><th></th></tr></thead>
            <tbody>
              <tr v-for="d in dishes" :key="d.code">
                <td class="tiny"><b>{{ d.name }}</b><br /><span class="mono muted">{{ d.code }}</span></td>
                <td><input type="number" min="0" v-model.number="dishEdits[d.code].price" style="width:90px" /></td>
                <td><input type="number" min="0" v-model.number="dishEdits[d.code].daily_total" style="width:70px" /></td>
                <td class="mono tiny">{{ d.available }}（预{{ d.reserved }}｜耗{{ d.consumed }}）</td>
                <td><button class="ghost tiny" @click="saveDish(d)">保存</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div>
          <h4 class="tiny" style="margin:4px 0">套餐与可替换关系（补差，整数分）</h4>
          <div v-for="c in menu.combos" :key="c.code" class="item-card" style="margin-bottom:8px">
            <b class="tiny">{{ c.name }}（{{ c.code }}）整包 ¥{{ (c.price / 100).toFixed(2) }}</b>
            <div v-for="s in c.slots" :key="s.slot_key" class="tiny" style="margin-top:4px">
              「{{ s.name }}」默认 {{ s.default_dish.name }}（¥{{ (s.default_dish.price / 100).toFixed(2) }}）
              <div v-for="sub in s.substitutions" :key="sub.id" class="row" style="margin-top:4px">
                <span class="tiny">可换 {{ sub.dish.name }}（单点 ¥{{ (sub.dish.price / 100).toFixed(2) }}）补差</span>
                <input type="number" min="0" v-model.number="subEdits[sub.id]" style="width:80px" />
                <span class="tiny muted">分</span>
                <button class="ghost tiny" @click="saveSub(sub)">保存</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 桌次与轮次 -->
    <div class="card" style="margin-top:16px">
      <h3>🍽️ 桌次与轮次（结账另议：全部轮次结束才可关桌）</h3>
      <table>
        <thead><tr><th>桌次号</th><th>物理桌</th><th>状态</th><th>轮次概况</th><th>未收到</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="s in sessions" :key="s.id">
            <td class="mono"><b>{{ s.code }}</b></td>
            <td>{{ s.physical_table_no }}</td>
            <td><span class="badge" :class="s.status === 'active' ? 'b-cooking' : 'b-cancelled'">
              {{ s.status === 'active' ? '用餐中' : '已结束' }}</span></td>
            <td>
              <div v-for="r in s.rounds" :key="r.id" class="tiny">
                第{{ r.round_no }}轮（{{ r.dispatch_policy === 'batch' ? '齐套' : '分次' }}）：
                <span class="badge" :class="r.status === 'ended' ? 'b-served' : 'b-cooking'">
                  {{ r.status === 'ended' ? '已结束' : '进行中' }}</span>
                <span v-for="l in r.lines" :key="l.id">
                  ｜L{{ l.line_no }} {{ l.dish_name }} {{ l.served_qty }}/{{ l.qty }}
                  <span class="badge b-{{ l.status }}">{{ lineText(l.status) }}</span>
                </span>
              </div>
            </td>
            <td><span class="pill-count" v-if="s.not_received_count">{{ s.not_received_count }}</span><span v-else>0</span></td>
            <td>
              <button v-if="s.status === 'active'" class="primary" @click="closeSession(s)">关桌结账</button>
              <span v-else class="tiny muted">已于 {{ fmt(s.ended_at) }} 关桌</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 事件流 -->
    <div class="card" style="margin-top:16px">
      <h3>📜 事件流（最近 100 条）</h3>
      <table>
        <thead><tr><th>时刻</th><th>事件</th><th>操作人</th><th>桌次</th><th>内容</th></tr></thead>
        <tbody>
          <tr v-for="(e, idx) in events" :key="idx">
            <td class="mono">{{ fmt(e.ts) }}</td>
            <td><b>{{ e.kind }}</b></td>
            <td>{{ e.actor }}</td>
            <td class="mono">{{ e.session_id ?? '—' }}</td>
            <td class="tiny muted">{{ JSON.stringify(e.payload) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { api, uuidKey } from '../api/client'

const clock = ref(0)
const lastTick = ref(null)
const disposals = ref([])
const sessions = ref([])
const events = ref([])
const dishes = ref([])
const menu = ref({ revision: 0, combos: [] })
const dishEdits = reactive({})
const subEdits = reactive({})
const customSec = ref(60)
const presets = [
  { v: 60, label: '1 分钟' }, { v: 120, label: '2 分钟' }, { v: 360, label: '6 分钟' },
  { v: 480, label: '8 分钟' }, { v: 600, label: '10 分钟' },
]
let timer = null
const fmt = (sec) => sec == null ? '—' :
  `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`
const lineText = (s) => ({
  active: '进行中', fully_served: '全到桌', cancelled: '已取消', draft: '草稿',
}[s])
const openDisposals = computed(() => disposals.value.filter((t) => t.status === 'open'))

async function loadAll() {
  const [c, d, s, e, ds, m] = await Promise.all([
    api.get('/clock'), api.get('/disposals'), api.get('/sessions'), api.get('/events?limit=100'),
    api.get('/dishes'), api.get('/menu/combos'),
  ])
  clock.value = c.now
  disposals.value = d
  sessions.value = s
  events.value = e
  dishes.value = ds
  menu.value = m
  for (const x of ds) {
    if (!dishEdits[x.code]) dishEdits[x.code] = { price: x.price, daily_total: x.daily_total }
  }
  for (const cb of m.combos) {
    for (const sl of cb.slots) {
      for (const sub of sl.substitutions) {
        if (!(sub.id in subEdits)) subEdits[sub.id] = sub.surcharge
      }
    }
  }
}
async function saveDish(d) {
  try {
    await api.patch(`/menu/dishes/${d.code}`, dishEdits[d.code])
    window.$toast(`${d.name} 已保存，菜单修订已 +1`)
    await loadAll()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function saveSub(sub) {
  try {
    const r = await api.patch(`/menu/substitutions/${sub.id}`, { surcharge: subEdits[sub.id] })
    window.$toast(`补差已保存，当前菜单修订 r${r.revision}`)
    await loadAll()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function advance(sec) {
  if (!sec || sec <= 0) return window.$toast('请输入有效秒数', 'err')
  try {
    lastTick.value = await api.post('/clock/advance', { seconds: sec })
    await loadAll()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function confirmDisposal(t) {
  const note = prompt(`确认处置 ${t.work_item_code}？可填写处理方式（员工餐/报废等）`, '') ?? ''
  try {
    await api.post(`/disposals/${t.id}/confirm`, { note }, uuidKey())
    window.$toast('处置已确认')
    loadAll()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function closeSession(s) {
  if (!confirm(`确认关桌 ${s.code}？仍有未结束轮次时会被拒绝。`)) return
  try {
    await api.post(`/sessions/${s.id}/close`, {})
    window.$toast('桌次已关闭')
    loadAll()
  } catch (e) { window.$toast(e.message, 'err') }
}

onMounted(() => { loadAll(); timer = setInterval(loadAll, 4000) })
onUnmounted(() => clearInterval(timer))
</script>
