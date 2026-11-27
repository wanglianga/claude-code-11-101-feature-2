<template>
  <div v-if="b">
    <div class="grid cols-3" style="margin-bottom:16px">
      <div class="kpi"><div class="v" style="color:var(--purple)">{{ withdrawn.length }}</div><div class="k">已撤场待通车核查</div></div>
      <div class="kpi"><div class="v" style="color:var(--red)">{{ active.length }}</div><div class="k">仍在施工（会阻塞联合通车）</div></div>
      <div class="kpi"><div class="v" style="color:var(--green)">{{ opened.length }}</div><div class="k">已签发通车确认</div></div>
    </div>

    <div class="alert blue">
      复核员须为<b>另一名人员</b>（不能是批准申请的调度员），依据现场布控回执、人员清点与设备撤离记录核查；
      存在共享防护时，系统按引用关系求出<b>联合通车组</b>，组内全部撤场且无遗留项后才生成一张联合恢复通车确认。
    </div>

    <div class="card" v-for="p in reviewable" :key="p.id">
      <div class="card-title">
        <h3>{{ p.code }} · {{ p.title }}
          <span class="tag purple" style="margin-left:8px" v-if="p.status==='withdrawn'">已撤场</span>
          <span class="tag red" style="margin-left:8px" v-else>{{ p.status_label }}</span>
        </h3>
        <router-link class="btn sm" :to="`/permits/${p.id}`">完整详情</router-link>
      </div>
      <OpeningPanel :permit="p" />
    </div>

    <div class="card" v-if="opened.length">
      <div class="card-title"><h3>已签发的通车确认</h3></div>
      <table class="tbl">
        <thead><tr><th>确认编号</th><th>联合许可</th><th>范围</th><th>复核员</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="p in opened" :key="p.id">
            <td><b>{{ p.opening.code }}</b></td>
            <td>{{ p.opening.permit_codes.join('、') }}</td>
            <td class="mono">{{ p.opening.scope[0] }}–{{ p.opening.scope[1] }}m（{{ p.opening.scope_length_m }}m）</td>
            <td>{{ p.opening.reviewer_name }}</td>
            <td class="small muted">{{ fmt(p.opening.created_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { boardStore, refreshBoard } from '../store.js'
import OpeningPanel from '../components/OpeningPanel.vue'

const b = computed(() => boardStore.board)
onMounted(() => refreshBoard(false))
const all = computed(() => b.value?.permits || [])
const withdrawn = computed(() => all.value.filter((p) => p.status === 'withdrawn'))
const active = computed(() => all.value.filter((p) => p.status === 'active'))
const opened = computed(() => all.value.filter((p) => p.opening))
const reviewable = computed(() =>
  all.value.filter((p) => ['withdrawn', 'active'].includes(p.status) && p.current_revision > 0)
)
function fmt(s) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : '' }
</script>
