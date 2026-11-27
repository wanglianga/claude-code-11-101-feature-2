<template>
  <div>
    <div class="row" style="margin-bottom:10px">
      <button class="btn primary" :disabled="loading" @click="load">
        {{ pre ? '重新核查通车条件' : '依据现场回执核查通车条件' }}
      </button>
      <span v-if="pre" class="tag" :class="pre.can_open ? 'green' : 'red'">
        {{ pre.can_open ? '条件满足，可签发' : '条件未满足，禁止生成通车确认' }}
      </span>
    </div>

    <div v-if="pre" class="alert" :class="pre.can_open ? 'green' : 'red'">
      {{ pre.message }}
    </div>

    <div v-if="pre?.scope" class="small muted" style="margin-bottom:8px">
      联合控制范围：<b class="mono">{{ fmtM(pre.scope.start_m) }}–{{ fmtM(pre.scope.end_m) }}</b>
      ，总长 <b>{{ pre.scope.length }}</b> m
    </div>

    <div v-if="pre?.shared_zones?.length" style="margin-bottom:10px">
      <b class="small">共享控制段：</b>
      <span v-for="z in pre.shared_zones" :key="z.zone_id" class="tag purple" style="margin:3px">
        {{ fmtM(z.start_m) }}–{{ fmtM(z.end_m) }} · {{ z.permit_codes.join(' + ') }}
      </span>
    </div>

    <table class="tbl" v-if="pre">
      <thead><tr><th>许可</th><th>状态</th><th>核查结论 / 仍需完成的操作</th></tr></thead>
      <tbody>
        <tr v-for="g in pre.group" :key="g.permit_id">
          <td><b>{{ g.code }}</b><div class="small muted">{{ g.title }}</div></td>
          <td><span class="tag" :class="g.is_withdrawn ? 'purple' : 'amber'">{{ statusLabel(g.status) }}</span></td>
          <td>
            <span v-if="g.can_open" style="color:var(--green)">✓ 人员设备清场、控制回执齐全</span>
            <span v-else style="color:var(--red)">✗ {{ g.required_action }}</span>
            <div v-if="g.people_on_site?.length" class="small" style="color:var(--red)">
              仍在场：{{ g.people_on_site.map(x=>x.name).join('、') }}
            </div>
            <div v-if="g.equipment_on_site?.length" class="small" style="color:var(--amber)">
              未撤设备：{{ g.equipment_on_site.map(x=>x.name).join('、') }}
            </div>
          </td>
        </tr>
      </tbody>
    </table>

    <div class="row" style="margin-top:14px" v-if="pre">
      <textarea class="input" style="max-width:420px" v-model="note"
                placeholder="复核意见（依据哪些现场回执/清点记录）"></textarea>
      <button class="btn success" :disabled="!pre.can_open || issuing || user?.role!=='reviewer'" @click="issue">
        复核员签发联合恢复通车确认
      </button>
      <span v-if="user?.role!=='reviewer'" class="small muted">仅复核员账号可签发（且不能是批准该许可的人）</span>
    </div>

    <div v-if="permit.opening" class="alert green" style="margin-top:12px">
      ✓ 已签发恢复通车确认 <b>{{ permit.opening.code }}</b>，联合许可：{{ permit.opening.permit_codes.join('、') }}，
      范围 {{ permit.opening.scope[0] }}–{{ permit.opening.scope[1] }}m；防护设备解除指令已下发模拟器。
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import api from '../api.js'
import { refreshBoard, session } from '../store.js'
import { toast } from '../toast.js'

const props = defineProps({ permit: Object })
const user = session.user
const pre = ref(null)
const loading = ref(false)
const issuing = ref(false)
const note = ref('现场布控回执、人员清点与设备撤离记录核对无误，同意恢复通车。')

function fmtM(m) { return `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}` }
function statusLabel(s) {
  return { submitted: '待批准', approved: '待布控/开工', active: '施工中', withdrawn: '已撤场', opened: '已通车', revoked: '已撤销' }[s] || s
}

async function load() {
  loading.value = true
  try {
    const { data } = await api.get(`/api/review/permits/${props.permit.id}/precheck`)
    pre.value = data
  } catch (e) {
    toast(e.response?.data?.detail || e.message, 'error')
  } finally { loading.value = false }
}

async function issue() {
  issuing.value = true
  try {
    const { data } = await api.post(`/api/review/permits/${props.permit.id}/opening`, { note: note.value })
    toast(`通车确认 ${data.opening_code} 已签发`, 'success', 6000)
    pre.value = null
    await refreshBoard(false)
  } catch (e) {
    const d = e.response?.data?.detail
    if (d?.precheck) pre.value = d.precheck
    toast(d?.message || d || e.message, 'error', 7000)
  } finally { issuing.value = false }
}
</script>
