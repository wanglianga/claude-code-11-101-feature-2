<template>
  <div v-if="b">
    <div class="card">
      <div class="card-title">
        <h3>📡 布控模拟器（全虚构，不连接真实设施）</h3>
        <span class="sub">可对每台设备设置自动成功 / 自动拒绝 / 人工触发与延迟；所有回执按 receipt_no 幂等、按修订号判旧</span>
      </div>
      <table class="tbl">
        <thead><tr>
          <th>设备编码</th><th>名称</th><th>位置</th><th>范围</th><th>状态</th>
          <th>模拟行为</th><th>延迟(s)</th>
        </tr></thead>
        <tbody>
          <tr v-for="d in b.devices" :key="d.id">
            <td class="mono small">{{ d.code }}</td>
            <td>{{ d.name }}</td>
            <td class="mono small">{{ d.position_label || '—' }}</td>
            <td>
              <span class="tag blue" v-if="d.scope_type==='unit'">{{ d.unit_code }} 单元</span>
              <span class="tag" v-else>精确点段</span>
            </td>
            <td><span class="tag" :class="devColor(d.status)">{{ devLabel(d.status) }}</span></td>
            <td>
              <select class="input sm-input" :value="d.sim_mode" @change="saveCfg(d, $event.target.value, null)">
                <option value="auto_success">自动成功</option>
                <option value="auto_reject">自动拒绝</option>
                <option value="manual">人工触发</option>
              </select>
            </td>
            <td>
              <input class="input sm-delay" type="number" min="0" max="30" step="0.2" :value="d.sim_delay_seconds"
                     @change="saveCfg(d, null, Number($event.target.value))" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="grid cols-2">
      <div class="card">
        <div class="card-title"><h3>指令队列（可延迟 / 拒绝 / 重传）</h3>
          <button class="btn sm" @click="refreshBoard(false)">刷新</button>
        </div>
        <div v-for="c in b.commands.slice(0, 18)" :key="c.id"
             style="padding:10px 0;border-bottom:1px solid var(--line)">
          <div class="row">
            <span class="tag" :class="c.action==='deploy' ? 'blue' : 'amber'">{{ c.action==='deploy' ? '布控' : '解除' }}</span>
            <b class="mono small">{{ c.command_no }}</b>
            <span class="tag" :class="c.status==='pending' ? 'amber' : 'green'">{{ c.status==='pending' ? '待回执' : '已回执' }}</span>
            <span class="spacer"></span>
            <span class="small muted">{{ permitCode(c.permit_id) }} R{{ c.revision_no }}</span>
          </div>
          <div class="row" style="margin-top:7px">
            <button class="btn sm success" @click="respond(c, 'confirmed', 0)">立即回成功</button>
            <button class="btn sm danger" @click="respond(c, 'rejected', 0)">立即回拒绝</button>
            <input class="input sm-delay" type="number" min="0" max="30" step="0.5" v-model.number="delays[c.id]" placeholder="延迟s" />
            <button class="btn sm primary" @click="respond(c, 'confirmed', delays[c.id] || 2)">
              延迟 {{ delays[c.id] || 2 }}s 回成功
            </button>
            <button class="btn sm" @click="retransmitCmd(c)">重传最后回执</button>
          </div>
        </div>
        <div v-if="!b.commands.length" class="muted small">暂无指令，请到现场布控页下发。</div>
      </div>

      <div>
        <div class="card" style="border-color:#fca5a5">
          <div class="card-title"><h3 style="color:var(--red)">🧪 注入迟到 / 旧修订回执</h3></div>
          <p class="small muted" style="margin-top:0">
            用于验证“旧解除回执晚到”：选择许可与一个已经失效的旧修订号（如撤销/重核前的 R1），
            系统必须标记 <span class="tag red">stale</span> 且不得重开旧许可。
          </p>
          <div class="grid cols-2">
            <div class="field"><label>许可</label>
              <select class="input" v-model="inject.permit_id">
                <option v-for="p in b.permits" :key="p.id" :value="p.id">{{ p.code }}（当前 R{{ p.current_revision }}）</option>
              </select>
            </div>
            <div class="field"><label>引用修订号</label><input class="input" type="number" min="1" v-model.number="inject.revision_no" /></div>
            <div class="field"><label>动作</label>
              <select class="input" v-model="inject.action"><option value="remove">解除/通车</option><option value="deploy">布控</option></select>
            </div>
            <div class="field"><label>结果</label>
              <select class="input" v-model="inject.result"><option value="confirmed">成功</option><option value="rejected">拒绝</option></select>
            </div>
          </div>
          <div class="row">
            <button class="btn danger" @click="injectNow(0)">立即注入</button>
            <button class="btn amber" @click="injectNow(3)">延迟 3s 注入（模拟晚到）</button>
          </div>
        </div>

        <div class="card">
          <div class="card-title"><h3>回执流（幂等 / 判旧）</h3></div>
          <div style="max-height:430px;overflow:auto">
            <div v-for="r in b.receipts.slice(0, 30)" :key="r.id"
                 style="padding:9px 0;border-bottom:1px dashed var(--line)">
              <div class="row">
                <span class="tag" :class="dispColor(r.disposition)">{{ dispLabel(r.disposition) }}</span>
                <span class="tag" :class="r.result==='confirmed' ? 'green' : 'red'">{{ r.result==='confirmed' ? '成功' : '拒绝' }}</span>
                <span class="small">{{ permitCode(r.permit_id) }} R{{ r.revision_no }} {{ r.action==='deploy' ? '布控' : '解除' }}</span>
                <span class="spacer"></span>
                <button class="btn sm" @click="retransmitRcpt(r)">重传同一回执</button>
              </div>
              <div class="small mono muted" style="word-break:break-all">{{ r.receipt_no }} · {{ r.source }}</div>
              <div v-if="r.note" class="small" :style="{color: r.disposition==='stale' ? 'var(--red)' : 'var(--muted)'}">{{ r.note }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive } from 'vue'
import api from '../api.js'
import { boardStore, refreshBoard } from '../store.js'
import { toast } from '../toast.js'

const b = computed(() => boardStore.board)
const delays = reactive({})
const inject = reactive({ permit_id: 1, revision_no: 1, action: 'remove', result: 'confirmed' })

onMounted(async () => { await refreshBoard(false); if (b.value?.permits[0]) inject.permit_id = b.value.permits[0].id })

function permitCode(id) { return b.value?.permits.find((p) => p.id === id)?.code || `#${id}` }
function devLabel(s) {
  return { idle: '待下发', ordered: '已下发', confirmed: '已确认生效', rejected: '被拒绝', removing: '解除中', removed: '已拆除' }[s] || s
}
function devColor(s) {
  return { confirmed: 'green', removed: 'green', rejected: 'red', removing: 'amber', ordered: 'blue' }[s] || ''
}
function dispLabel(d) { return { applied: 'applied 已应用', duplicate: 'duplicate 重复', stale: 'stale 过期修订' }[d] || d }
function dispColor(d) { return { applied: 'green', duplicate: 'amber', stale: 'red' }[d] || '' }

async function saveCfg(d, mode, delay) {
  const body = {}
  if (mode) body.sim_mode = mode
  if (delay !== null) body.sim_delay_seconds = delay
  try {
    await api.put(`/api/simulator/devices/${d.id}/config`, body)
    toast('设备模拟配置已保存')
    refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}

async function respond(c, result, delaySeconds) {
  try {
    const { data } = await api.post(`/api/simulator/commands/${c.id}/respond`, { result, delay_seconds: delaySeconds })
    if (data.scheduled) toast(`已安排 ${delaySeconds}s 后回执`, 'info')
    else toast(`回执已处理：${data.disposition}`, data.disposition === 'applied' ? 'success' : 'info')
    setTimeout(() => refreshBoard(false), delaySeconds * 1000 + 500)
    refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}

async function retransmitCmd(c) {
  try {
    const { data } = await api.post(`/api/simulator/commands/${c.id}/retransmit-last`)
    toast(data.message || data.disposition, data.disposition === 'duplicate' ? 'info' : 'success', 6000)
    refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}
async function retransmitRcpt(r) {
  const { data } = await api.post(`/api/simulator/receipts/${r.id}/retransmit`)
  toast(data.message || data.disposition, 'info', 6000)
  refreshBoard(false)
}
async function injectNow(delay) {
  try {
    const { data } = await api.post('/api/simulator/inject', { ...inject, delay_seconds: delay })
    toast(data.message || `注入结果：${data.disposition}`, data.disposition === 'stale' ? 'error' : 'success', 7000)
    if (delay > 0) setTimeout(() => refreshBoard(false), delay * 1000 + 400)
    refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail || e.message, 'error') }
}
</script>

<style scoped>
.sm-input { width: 120px; padding: 4px 8px; font-size: 12px; }
.sm-delay { width: 64px; padding: 4px 8px; font-size: 12px; }
</style>
