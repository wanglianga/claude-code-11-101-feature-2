<template>
  <div>
    <!-- 未开工 -->
    <div v-if="!permit.session">
      <div v-if="permit.can_check_in" class="alert green">
        当前许可有效，且 R{{ permit.current_revision }} 全部 {{ permit.items_total }} 项控制已确认生效，可以签到开工。
      </div>
      <div v-else class="alert red">
        尚不能开工：{{ permit.status === 'approved' ? `还有 ${permit.missing_controls_count} 项控制/入口告知未确认` : `许可状态为「${permit.status_label}」` }}。
        审批通过不等于防护完成。
      </div>
      <button class="btn success" :disabled="!permit.can_check_in || busy" @click="checkIn()">
        全班组签到开工（{{ permit.team?.name }}）
      </button>
    </div>

    <!-- 已开工 / 撤场后 -->
    <div v-else>
      <div class="row" style="margin-bottom:10px">
        <span class="tag" :class="permit.session.status === 'on_site' ? 'red' : 'purple'">
          {{ permit.session.status === 'on_site' ? '人员在场施工中' : '已登记撤场' }}
        </span>
        <span class="muted small" v-if="permit.session.check_in_at">签到 {{ fmt(permit.session.check_in_at) }}</span>
        <span class="muted small" v-if="permit.session.withdraw_at">撤场 {{ fmt(permit.session.withdraw_at) }}</span>
        <span class="spacer"></span>
        <button class="btn sm" :disabled="busy || permit.session.status!=='on_site'" @click="checkOutAll">
          一键清点全部退场
        </button>
      </div>

      <h4 style="margin:6px 0">现场人员（{{ onSiteCount }} 人仍在场）</h4>
      <div class="pill-list" style="margin-bottom:12px">
        <span v-for="pr in permit.session.presences" :key="pr.id" class="tag"
              :class="pr.state === 'on_site' ? 'red' : 'green'" style="padding:5px 10px">
          {{ pr.name }} <span class="muted">{{ pr.badge_no }}</span>
          <a v-if="pr.state==='on_site'" href="javascript:void(0)" style="margin-left:4px"
             @click="checkOutOne(pr.id)">退场 ×</a>
          <span v-else>✓</span>
        </span>
      </div>

      <h4 style="margin:6px 0">施工设备撤离（{{ equipLeft }} 台未撤）</h4>
      <table class="tbl" style="margin-bottom:12px">
        <tbody>
          <tr v-for="e in permit.session.equipment" :key="e.id">
            <td style="width:40%">{{ e.name }} <span class="muted small">{{ e.code }}</span></td>
            <td>
              <span class="tag" :class="e.state==='removed' ? 'green' : 'amber'">
                {{ e.state === 'removed' ? '已撤离' : '仍在现场' }}
              </span>
            </td>
            <td style="text-align:right">
              <button v-if="e.state!=='removed'" class="btn sm" @click="removeEquip(e.id, true)">登记撤离</button>
              <button v-else class="btn sm ghost" @click="removeEquip(e.id, false)">撤销</button>
            </td>
          </tr>
        </tbody>
      </table>

      <div v-if="blocker" class="alert red">
        <b>不能生成撤场/通车流程：</b>{{ blocker.message }}
        <ul v-if="blocker.people_on_site?.length">
          <li>未清点退场人员：{{ blocker.people_on_site.map(x=>x.name).join('、') }}</li>
        </ul>
        <ul v-if="blocker.equipment_on_site?.length">
          <li>未撤离设备：{{ blocker.equipment_on_site.map(x=>x.name).join('、') }}</li>
        </ul>
      </div>

      <button class="btn amber" :disabled="busy || permit.status!=='active'" @click="withdraw">
        清点完成，登记撤场
      </button>
      <span v-if="permit.status==='withdrawn'" class="tag purple" style="margin-left:8px">已撤场，等待复核员通车确认</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import api from '../api.js'
import { refreshBoard } from '../store.js'
import { toast } from '../toast.js'

const props = defineProps({ permit: Object })
const busy = ref(false)
const blocker = ref(null)

const onSiteCount = computed(() => props.permit.session?.presences.filter(p => p.state === 'on_site').length || 0)
const equipLeft = computed(() => props.permit.session?.equipment.filter(e => e.state === 'on_site').length || 0)

function fmt(s) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : '' }

function showErr(e) {
  const d = e.response?.data?.detail
  if (d && typeof d === 'object') {
    blocker.value = d
    toast(d.message || '操作被门禁拦截', 'error', 6000)
  } else {
    toast(d || e.message, 'error')
  }
}

async function run(fn, ok) {
  busy.value = true
  blocker.value = null
  try {
    await fn()
    if (ok) toast(ok, 'success')
    await refreshBoard(false)
  } catch (e) { showErr(e) } finally { busy.value = false }
}

const checkIn = () => run(() => api.post(`/api/crew/permits/${props.permit.id}/check-in`, {}), '签到成功，允许开工')
const checkOutAll = () => run(() => api.post(`/api/crew/sessions/${props.permit.session.id}/check-out-all`, {}), '已全部清点退场')
const checkOutOne = (id) => run(() => api.post(`/api/crew/presences/${id}/check-out`, {}), '该人员已退场')
const removeEquip = (id, removed) => run(() => api.post(`/api/crew/equipment/${id}/remove`, { removed }))
const withdraw = () => run(() => api.post(`/api/crew/permits/${props.permit.id}/withdraw`), '撤场登记成功')
</script>
