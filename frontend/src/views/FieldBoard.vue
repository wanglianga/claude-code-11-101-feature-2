<template>
  <div v-if="b">
    <div class="grid cols-4" style="margin-bottom:16px">
      <div class="kpi"><div class="v" style="color:var(--amber)">{{ pendingCount }}</div><div class="k">待确认控制项</div></div>
      <div class="kpi"><div class="v" style="color:var(--purple)">{{ pendingEntrance }}</div><div class="k">未完成入口告知</div></div>
      <div class="kpi"><div class="v" style="color:var(--red)">{{ failedCount }}</div><div class="k">被拒绝/需重做</div></div>
      <div class="kpi"><div class="v">{{ b.devices.length }}</div><div class="k">虚构模拟设备</div></div>
    </div>

    <div class="alert blue">
      现场员接单后须对<b>警示、隔离、入口告知</b>逐项确认；可“现场逐项确认”，也可下发指令后由
      <router-link to="/simulator">布控模拟器</router-link> 回传确认/拒绝（支持延迟与重传）。审批通过不代表防护完成。
    </div>

    <div class="card" v-for="p in activePermits" :key="p.id">
      <div class="card-title">
        <div>
          <h3 style="display:inline">{{ p.code }} · {{ p.title }}</h3>
          <span class="tag dot" style="margin-left:10px"
                :style="{ background: color(p.status)+'22', color: color(p.status) }">{{ p.status_label }}</span>
        </div>
        <router-link class="btn sm" :to="`/permits/${p.id}`">完整办理页</router-link>
      </div>
      <ChecklistPanel :permit="p" />
    </div>
    <div v-if="!activePermits.length" class="card muted">暂无已批准、待布控的申请。</div>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { boardStore, refreshBoard, STATUS_COLORS } from '../store.js'
import ChecklistPanel from '../components/ChecklistPanel.vue'

const b = computed(() => boardStore.board)
onMounted(() => refreshBoard(false))

const activePermits = computed(() =>
  (b.value?.permits || []).filter((p) => p.current_revision > 0 && ['approved', 'active', 'withdrawn'].includes(p.status))
)
const allItems = computed(() => activePermits.value.flatMap((p) => p.items))
const pendingCount = computed(() => allItems.value.filter((i) => i.status === 'pending').length)
const failedCount = computed(() => allItems.value.filter((i) => i.status === 'failed').length)
const pendingEntrance = computed(() =>
  allItems.value.filter((i) => i.category === 'entrance_notice' && i.status !== 'confirmed').length
)
function color(s) { return STATUS_COLORS[s] || '#64748b' }
</script>
