<template>
  <div v-if="b">
    <div class="alert blue">
      门禁：只有<b>当前许可有效且全部控制（含每个实际封闭入口的告知）确认生效</b>时才能签到开工；
      撤场前必须<b>全员清点退场、全部施工设备撤离</b>。共用防护未解除不影响撤场登记，但会阻塞通车确认。
    </div>

    <div class="card" v-for="p in permits" :key="p.id">
      <div class="card-title">
        <div>
          <h3 style="display:inline">{{ p.code }} · {{ p.title }}</h3>
          <span class="tag dot" style="margin-left:10px"
                :style="{ background: color(p.status)+'22', color: color(p.status) }">{{ p.status_label }}</span>
          <span class="tag" style="margin-left:6px">{{ p.team?.name }}</span>
        </div>
        <router-link class="btn sm" :to="`/permits/${p.id}`">详情</router-link>
      </div>
      <CrewPanel :permit="p" />
    </div>
    <div v-if="!permits.length" class="card muted">暂无可办理的施工任务。</div>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { boardStore, refreshBoard, STATUS_COLORS } from '../store.js'
import CrewPanel from '../components/CrewPanel.vue'

const b = computed(() => boardStore.board)
onMounted(() => refreshBoard(false))
const permits = computed(() =>
  (b.value?.permits || []).filter((p) =>
    p.current_revision > 0 && ['approved', 'active', 'withdrawn'].includes(p.status)
  )
)
function color(s) { return STATUS_COLORS[s] || '#64748b' }
</script>
