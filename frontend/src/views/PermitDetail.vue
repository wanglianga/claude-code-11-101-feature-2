<template>
  <div v-if="p">
    <div class="card">
      <div class="row" style="margin-bottom:6px">
        <router-link to="/permits" class="small">← 返回申请列表</router-link>
        <span class="spacer"></span>
        <span class="tag dot" :style="{ background: color + '22', color }">{{ p.status_label }}</span>
        <span class="tag blue">当前修订 R{{ p.current_revision || '—' }}</span>
      </div>
      <h2 style="margin:0 0 4px">{{ p.code }} · {{ p.title }}</h2>
      <div class="grid cols-4" style="margin-top:14px">
        <div><div class="small muted">车道</div><b>第 {{ p.lane_no }} 车道（单向共 3 条）</b></div>
        <div><div class="small muted">作业区间</div><b class="mono">{{ p.work_start_label }}–{{ p.work_end_label }}</b>（{{ p.work_length_m }}m）</div>
        <div><div class="small muted">作业时段</div><b class="small">{{ fmt(p.work_start_at) }} 至 {{ fmt(p.work_end_at) }}</b></div>
        <div><div class="small muted">施工班组</div><b>{{ p.team?.name }}</b><div class="small muted">{{ p.contact_name }} {{ p.contact_phone }}</div></div>
      </div>

      <!-- 调度员审批 -->
      <div v-if="['submitted','draft'].includes(p.status) && user?.role==='dispatcher'" class="divider"></div>
      <div v-if="['submitted','draft'].includes(p.status) && user?.role==='dispatcher'">
        <div class="row">
          <b>批准时选择控制组织方式：</b>
          <label class="row small"><input type="radio" value="precise" v-model="strategy" /> 精确分段（推荐）</label>
          <label class="row small"><input type="radio" value="unit100" v-model="strategy" /> 100m 单元向外取整</label>
          <span class="spacer"></span>
          <button class="btn success" @click="approve">批准申请并生成控制修订 R1</button>
          <button class="btn danger" @click="reasonMode='reject'">驳回</button>
        </div>
        <div v-if="actionError" class="alert red" style="margin-top:10px">
          <b>{{ actionError.message }}</b>
          <ul v-if="actionError.conflicts"><li v-for="c in actionError.conflicts" :key="c.permit_id">{{ c.reason }}</li></ul>
        </div>
      </div>

      <!-- 撤销 / 重核 -->
      <div v-if="['approved','active','withdrawn'].includes(p.status) && user?.role==='dispatcher'" class="row" style="margin-top:14px">
        <button class="btn danger sm" @click="reasonMode='revoke'">临时撤销许可</button>
        <span class="small muted">撤销后当前修订立即失效，班组不能开工；共享区段引用同步重算</span>
      </div>
      <div v-if="p.status==='revoked'">
        <div class="alert red"><b>许可已临时撤销：</b>{{ p.revoke_reason }}</div>
        <button v-if="user?.role==='dispatcher'" class="btn primary" @click="reissue">重新核发（生成 R{{ p.current_revision + 1 }}，全部控制须重新确认）</button>
      </div>
      <div v-if="p.status==='rejected'" class="alert amber">已驳回：{{ p.reject_reason }}</div>
    </div>

    <div v-if="p.current_revision>0" class="grid" style="grid-template-columns: 1.25fr .75fr; align-items:start">
      <div>
        <div class="card">
          <div class="card-title">
            <h3>① 现场布控逐项确认（警示 · 隔离 · 入口告知）</h3>
            <span class="tag" :class="p.missing_controls_count ? 'amber' : 'green'">
              {{ p.items_confirmed }}/{{ p.items_total }} 已确认
            </span>
          </div>
          <ChecklistPanel :permit="p" />
        </div>

        <div class="card">
          <div class="card-title"><h3>② 班组签到与进退场</h3></div>
          <CrewPanel :permit="p" />
        </div>

        <div class="card">
          <div class="card-title"><h3>③ 复核员通车确认</h3></div>
          <OpeningPanel :permit="p" />
        </div>
      </div>

      <div>
        <div class="card">
          <div class="card-title"><h3>控制修订与范围</h3></div>
          <div v-for="r in [...p.revisions].reverse()" :key="r.id"
               class="alert" :class="revAlert(r.status)" style="margin-bottom:8px">
            <b>R{{ r.revision_no }} · {{ r.strategy==='unit100' ? '百米外包' : '精确分段' }} · {{ revStatus(r.status) }}</b>
            <div class="small">理论防护：{{ fmtM(r.theoretical_start_m) }}–{{ fmtM(r.theoretical_end_m) }}</div>
            <div class="small">实际控制：{{ fmtM(r.control_start_m) }}–{{ fmtM(r.control_end_m) }}（{{ r.control_length_m }}m）</div>
            <div class="small muted">{{ r.note }}</div>
          </div>
        </div>

        <div class="card">
          <div class="card-title"><h3>本许可最近回执</h3><router-link to="/simulator" class="btn sm">模拟器 →</router-link></div>
          <div v-if="!myReceipts.length" class="muted small">暂无回执</div>
          <div v-for="r in myReceipts.slice(0,12)" :key="r.id" class="small" style="padding:6px 0;border-bottom:1px dashed var(--line)">
            <span class="tag" :class="dispColor(r.disposition)">{{ dispLabel(r.disposition) }}</span>
            R{{ r.revision_no }} {{ r.action==='deploy' ? '布控' : '解除' }}
            {{ r.result==='confirmed' ? '成功' : '拒绝' }}
            <span class="muted">· {{ r.source }}</span>
            <div class="muted" style="word-break:break-all">{{ r.receipt_no }}</div>
            <div v-if="r.note" style="color:var(--red)">{{ r.note }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 原因弹窗 -->
    <div v-if="reasonMode" class="modal-mask" @click.self="reasonMode=''">
      <div class="modal">
        <h3>{{ reasonMode==='reject' ? '驳回申请' : '临时撤销许可' }}</h3>
        <textarea class="input" v-model="reason" :placeholder="reasonMode==='reject' ? '驳回原因' : '撤销原因（如现场突发情况）'"></textarea>
        <div class="row" style="justify-content:flex-end;margin-top:10px">
          <button class="btn" @click="reasonMode=''">取消</button>
          <button class="btn danger" @click="submitReason">确认</button>
        </div>
      </div>
    </div>
  </div>
  <div v-else class="card">加载申请中…</div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import api from '../api.js'
import { boardStore, refreshBoard, session, STATUS_COLORS } from '../store.js'
import { toast } from '../toast.js'
import ChecklistPanel from '../components/ChecklistPanel.vue'
import CrewPanel from '../components/CrewPanel.vue'
import OpeningPanel from '../components/OpeningPanel.vue'

const route = useRoute()
const user = session.user
const strategy = ref('precise')
const reasonMode = ref('')
const reason = ref('')
const actionError = ref(null)

if (!boardStore.board) refreshBoard(false)

const p = computed(() => boardStore.board?.permits.find((x) => x.id === Number(route.params.id)))
watch(p, (v) => { if (v) strategy.value = v.strategy }, { immediate: true })

const color = computed(() => STATUS_COLORS[p.value?.status] || '#64748b')
const myReceipts = computed(() =>
  (boardStore.board?.receipts || []).filter((r) => r.permit_id === Number(route.params.id))
)

function fmt(s) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : '' }
function fmtM(m) { return `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}` }
function revStatus(s) { return { current: '当前有效', superseded: '已被新修订取代', cancelled: '已随撤销失效', closed: '已结束' }[s] || s }
function revAlert(s) { return s === 'current' ? 'blue' : s === 'cancelled' ? 'red' : 'amber' }
function dispLabel(d) { return { applied: '已应用', duplicate: '重复回执', stale: '过期修订' }[d] || d }
function dispColor(d) { return { applied: 'green', duplicate: 'amber', stale: 'red' }[d] || '' }

async function approve() {
  actionError.value = null
  try {
    await api.post(`/api/permits/${p.value.id}/approve`, { strategy: strategy.value })
    toast('已批准，控制修订 R1 与布控清单已生成', 'success')
    await refreshBoard(false)
  } catch (e) {
    actionError.value = e.response?.data?.detail || { message: e.message }
  }
}

async function submitReason() {
  const path = reasonMode.value === 'reject' ? 'reject' : 'revoke'
  try {
    await api.post(`/api/permits/${p.value.id}/${path}`, { reason: reason.value })
    toast('操作成功', 'success')
    reasonMode.value = ''
    reason.value = ''
    await refreshBoard(false)
  } catch (e) {
    toast(e.response?.data?.detail?.message || e.message, 'error')
  }
}

async function reissue() {
  try {
    await api.post(`/api/permits/${p.value.id}/reissue`, { note: '重新核发，控制措施重新确认' })
    toast('已重新核发，新修订生效', 'success')
    await refreshBoard(false)
  } catch (e) {
    const d = e.response?.data?.detail
    toast(d?.message || d || e.message, 'error', 7000)
  }
}
</script>

<style scoped>
@media (max-width: 1100px) { .grid[style] { grid-template-columns: 1fr !important; } }
</style>
