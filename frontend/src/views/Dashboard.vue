<template>
  <div v-if="b">
    <div class="grid cols-4" style="margin-bottom:16px">
      <div class="kpi"><div class="v">{{ b.permits.length }}</div><div class="k">占道申请总数</div></div>
      <div class="kpi"><div class="v" style="color:var(--red)">{{ countStatus(['active']) }}</div><div class="k">正在施工</div></div>
      <div class="kpi"><div class="v" style="color:var(--purple)">{{ b.zones.filter(z => z.shared && z.status==='active').length }}</div><div class="k">共用防护区段</div></div>
      <div class="kpi"><div class="v" style="color:var(--green)">{{ countStatus(['opened']) }}</div><div class="k">已恢复通车</div></div>
    </div>

    <RoadDiagram :board="b" />

    <div class="grid cols-2">
      <div class="card">
        <div class="card-title"><h3>控制组织方式：本平台选择“精确分段 + 引用计数”</h3></div>
        <p class="small" style="margin-top:0">
          平台同时实现两种范围，可在新建/批准申请时切换。<b>默认采用按每份申请防护端点拆出的精确原子区段</b>，
          再按所有生效修订的端点做全局切分与引用对账：
        </p>
        <ul class="small">
          <li><b>精确分段（选用）</b>：A/B 防护为 K1+850–K2+550、K2+450–K3+050，联合 <b>1200m</b>，
            共享段恰为 K2+450–K2+550（100m）。无关出入口不被多封闭，引用关系最精确，直接回答“谁还不能撤”。</li>
          <li><b>百米单元外包（兼容既有编号）</b>：分别外包为 K1+800–K2+600、K2+400–K3+100，联合 <b>1300m</b>，
            共享段扩大为 K2+400–K2+600（200m）。现场可沿用 U18/U24 等固定单元编号，但会多封闭出入口。</li>
          <li><b>K1+820 石门坳入口</b>：精确起点 1850 &gt; 1820，不纳入；外包起点 1800 ≤ 1820，
            属于“实际封闭入口”，<b>必须进入告知与逐项确认清单</b>。</li>
        </ul>
        <div class="row">
          <span class="tag blue">精确联合 {{ ex.precise_union_length }}m</span>
          <span class="tag amber">外包联合 {{ ex.unit100_union_length }}m</span>
          <span class="tag red dot" v-if="ex.entrance_1820.unit100_included">K1+820 在外包模式必须告知</span>
        </div>
      </div>

      <div class="card">
        <div class="card-title"><h3>操作流转与角色</h3></div>
        <table class="tbl">
          <tr><td><span class="tag blue">调度员</span></td><td>批准/驳回申请、选择控制组织方式、临时撤销与重新核发</td></tr>
          <tr><td><span class="tag amber">现场员</span></td><td>接单布控，对警示、隔离、每个实际封闭入口的告知逐项确认；操作模拟器</td></tr>
          <tr><td><span class="tag purple">班组长</span></td><td>控制全部确认后签到开工；人员清点、设备撤离、登记撤场</td></tr>
          <tr><td><span class="tag green">复核员</span></td><td>依据现场回执做通车前联合核查，签发恢复通车确认（须为另一个人）</td></tr>
        </table>
        <div class="alert blue small" style="margin-bottom:0">
          审批通过 ≠ 防护完成：必须警示/隔离/入口告知全部确认生效，班组才能签到开工；
          人员未清点、设备未撤或仍有其他作业引用共享控制段时，系统不会生成恢复通车确认。
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <h3>占道申请列表</h3>
        <router-link class="btn primary sm" to="/permits">前往申请/审批 →</router-link>
      </div>
      <table class="tbl">
        <thead><tr>
          <th>编号</th><th>事项</th><th>车道</th><th>作业区间</th><th>方式</th><th>状态</th><th>修订</th><th></th>
        </tr></thead>
        <tbody>
          <tr v-for="p in b.permits" :key="p.id">
            <td class="mono"><b>{{ p.code }}</b></td>
            <td>{{ p.title }}</td>
            <td>{{ p.lane_no }} 车道</td>
            <td class="mono small">{{ p.work_start_label }}–{{ p.work_end_label }}</td>
            <td><span class="tag">{{ p.strategy === 'unit100' ? '百米外包' : '精确分段' }}</span></td>
            <td><span class="tag dot" :style="{ background: statusColor(p.status)+'22', color: statusColor(p.status) }">{{ p.status_label }}</span></td>
            <td>R{{ p.current_revision }}</td>
            <td><router-link class="btn sm" :to="`/permits/${p.id}`">办理</router-link></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
  <div v-else class="card">加载态势中…</div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import RoadDiagram from '../components/RoadDiagram.vue'
import { boardStore, refreshBoard, STATUS_COLORS } from '../store.js'

const b = computed(() => boardStore.board)
onMounted(() => !boardStore.board && refreshBoard(false))

const ex = computed(() => boardStore.board?.geometry_example || {})
function countStatus(list) {
  return (boardStore.board?.permits || []).filter((p) => list.includes(p.status)).length
}
function statusColor(s) { return STATUS_COLORS[s] || '#64748b' }
</script>
