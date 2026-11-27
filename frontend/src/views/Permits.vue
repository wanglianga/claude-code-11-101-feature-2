<template>
  <div>
    <div class="card">
      <div class="card-title">
        <h3>占道作业申请</h3>
        <div class="row">
          <select class="input" style="width:170px" v-model="filter">
            <option value="">全部状态</option>
            <option v-for="(label, key) in b?.status_labels || {}" :key="key" :value="key">{{ label }}</option>
          </select>
          <button v-if="user?.role==='dispatcher'" class="btn primary" @click="showCreate=true">+ 新建申请</button>
        </div>
      </div>
      <table class="tbl">
        <thead><tr>
          <th>编号/事项</th><th>班组</th><th>车道</th><th>作业区间</th><th>防护策略</th>
          <th>时段</th><th>状态</th><th></th>
        </tr></thead>
        <tbody>
          <tr v-for="p in filtered" :key="p.id">
            <td><b class="mono">{{ p.code }}</b><div class="small muted">{{ p.title }}</div></td>
            <td class="small">{{ p.team?.name }}</td>
            <td>{{ p.lane_no }} 车道</td>
            <td class="mono small">{{ p.work_start_label }}–{{ p.work_end_label }}<div class="muted">{{ p.work_length_m }}m</div></td>
            <td><span class="tag">{{ p.strategy === 'unit100' ? '百米外包' : '精确分段' }}</span></td>
            <td class="small muted">{{ fmt(p.work_start_at) }}<br />{{ fmt(p.work_end_at) }}</td>
            <td><span class="tag dot" :style="{ background: color(p.status)+'22', color: color(p.status) }">{{ p.status_label }}</span></td>
            <td><router-link class="btn sm primary" :to="`/permits/${p.id}`">办理</router-link></td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 新建申请 -->
    <div v-if="showCreate" class="modal-mask" @click.self="showCreate=false">
      <div class="modal wide">
        <h3>新建占道作业申请</h3>
        <p class="sub muted small">同一位置最多封闭一条车道：与生效中申请的作业区间重叠时，批准会被拦截。防护距离固定为前后各 150m。</p>
        <div class="grid cols-2">
          <div class="field"><label>事项标题</label><input class="input" v-model="form.title" placeholder="例：K4+200 路面修补" /></div>
          <div class="field"><label>施工班组</label>
            <select class="input" v-model="form.team_id">
              <option v-for="t in b?.teams" :key="t.id" :value="t.id">{{ t.name }}</option>
            </select>
          </div>
          <div class="field"><label>占用车道（单向 3 车道）</label>
            <select class="input" v-model.number="form.lane_no"><option :value="1">第一车道</option><option :value="2">第二车道</option><option :value="3">第三车道</option></select>
          </div>
          <div class="field"><label>控制组织方式</label>
            <select class="input" v-model="form.strategy">
              <option value="precise">精确分段（按防护端点）</option>
              <option value="unit100">100m 固定单元向外取整</option>
            </select>
          </div>
          <div class="field"><label>起点（米）</label><input class="input" type="number" step="10" v-model.number="form.work_start_m" /></div>
          <div class="field"><label>终点（米）</label><input class="input" type="number" step="10" v-model.number="form.work_end_m" /></div>
          <div class="field"><label>作业开始</label><input class="input" type="datetime-local" v-model="form.work_start_local" /></div>
          <div class="field"><label>作业结束</label><input class="input" type="datetime-local" v-model="form.work_end_local" /></div>
        </div>
        <div class="field"><label>备注</label><textarea class="input" v-model="form.submit_note"></textarea></div>

        <div class="alert blue small" v-if="preview">
          理论防护 {{ fmtM(preview.theo[0]) }}–{{ fmtM(preview.theo[1]) }}；
          {{ form.strategy === 'unit100' ? '百米外包后实际控制 ' + fmtM(preview.org[0]) + '–' + fmtM(preview.org[1]) : '精确控制与理论边界一致' }}
          <span v-if="preview.entrances.length">；范围内入口：{{ preview.entrances.map(e=>e.name).join('、') }}</span>
        </div>

        <div v-if="createError" class="alert red">{{ createError }}</div>
        <div class="row" style="justify-content:flex-end">
          <button class="btn" @click="showCreate=false">取消</button>
          <button class="btn primary" :disabled="saving" @click="save">提交申请</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api.js'
import { boardStore, refreshBoard, session, STATUS_COLORS } from '../store.js'
import { toast } from '../toast.js'

const router = useRouter()
const user = session.user
const b = computed(() => boardStore.board)
const filter = ref('')
const showCreate = ref(false)
const saving = ref(false)
const createError = ref('')

function todayAt(h, mi) {
  const d = new Date(); d.setHours(h, mi, 0, 0)
  const off = d.getTimezoneOffset()
  return new Date(d.getTime() - off * 60000).toISOString().slice(0, 16)
}
const form = reactive({
  title: '', lane_no: 2, work_start_m: 4600, work_end_m: 4900, strategy: 'precise', team_id: 1,
  work_start_local: todayAt(8, 0), work_end_local: todayAt(18, 0), submit_note: '',
})

const filtered = computed(() =>
  (b.value?.permits || []).filter((p) => !filter.value || p.status === filter.value)
)
function color(s) { return STATUS_COLORS[s] || '#64748b' }
function fmt(s) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '' }
function fmtM(m) { return `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}` }

const preview = computed(() => {
  if (!b.value || form.work_end_m <= form.work_start_m) return null
  const theo = [Math.max(0, form.work_start_m - 150), form.work_end_m + 150]
  let org = [...theo]
  if (form.strategy === 'unit100') {
    org[0] = Math.floor(theo[0] / 100) * 100
    org[1] = theo[1] % 100 === 0 ? theo[1] : (Math.floor(theo[1] / 100) + 1) * 100
  }
  const entrances = b.value.entrances.filter((e) => org[0] <= e.chainage_m && e.chainage_m < org[1])
  return { theo, org, entrances }
})

async function save() {
  saving.value = true
  createError.value = ''
  try {
    const payload = {
      ...form,
      work_start_at: new Date(form.work_start_local).toISOString(),
      work_end_at: new Date(form.work_end_local).toISOString(),
    }
    delete payload.work_start_local
    delete payload.work_end_local
    const { data } = await api.post('/api/permits', payload)
    toast('申请已提交，等待调度员批准', 'success')
    showCreate.value = false
    await refreshBoard(false)
    router.push(`/permits/${data.id}`)
  } catch (e) {
    createError.value = e.response?.data?.detail || e.message
  } finally { saving.value = false }
}
</script>
