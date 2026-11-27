<template>
  <div class="svg-wrap card" style="padding: 10px 12px">
    <svg :viewBox="`0 0 ${W} ${H}`" role="img" aria-label="路段控制态势图">
      <defs>
        <pattern id="hatch-red" width="8" height="8" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">
          <rect width="8" height="8" fill="#dc2626" />
          <line x1="0" y1="0" x2="0" y2="8" stroke="#fecaca" stroke-width="2.4" />
        </pattern>
        <pattern id="hatch-amber" width="8" height="8" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">
          <rect width="8" height="8" fill="#f59e0b" />
          <line x1="0" y1="0" x2="0" y2="8" stroke="#fef3c7" stroke-width="2.4" />
        </pattern>
        <pattern id="hatch-revoked" width="8" height="8" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">
          <rect width="8" height="8" fill="#991b1b" />
          <line x1="0" y1="0" x2="0" y2="8" stroke="#fca5a5" stroke-width="2.4" />
        </pattern>
        <marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
          <path d="M0,0 L8,3 L0,6 Z" fill="#1d4ed8" />
        </marker>
      </defs>

      <!-- 桩号轴与百米网格 -->
      <g>
        <line :x1="PAD_L" y1="34" :x2="PAD_L + PLOT_W" y2="34" stroke="#94a3b8" />
        <g v-for="m in minorTicks" :key="'mn' + m">
          <line :x1="x(m)" y1="31" :x2="x(m)" y2="37" stroke="#cbd5e1" stroke-width="0.6" />
        </g>
        <g v-for="m in majorTicks" :key="'mj' + m">
          <line :x1="x(m)" y1="28" :x2="x(m)" y2="40" stroke="#475569" />
          <text :x="x(m)" y="20" text-anchor="middle" font-size="11" fill="#334155" class="mono">
            {{ label(m) }}
          </text>
          <line :x1="x(m)" y1="40" :x2="x(m)" :y2="laneTop + roadH" stroke="#e2e8f0" stroke-width="1" />
        </g>
      </g>

      <!-- 入口标记 -->
      <g v-for="e in entranceLayout" :key="'ent' + e.id">
        <line :x1="x(e.chainage_m)" :y1="46" :x2="x(e.chainage_m)" :y2="56 + e.level * 16"
              :stroke="entColor(e.state)" stroke-width="1.2" />
        <path :d="`M${x(e.chainage_m) - 6},40 L${x(e.chainage_m) + 6},40 L${x(e.chainage_m)},50 Z`"
              :fill="entColor(e.state)" stroke="#fff" stroke-width="1" />
        <text :x="x(e.chainage_m)" :y="66 + e.level * 16" text-anchor="middle" font-size="10.5"
              :fill="entColor(e.state)" font-weight="700">
          {{ e.name }}
          <tspan font-weight="500" fill="#64748b" font-size="9.5">
            {{ e.chainage_m }}m · {{ e.done }}/{{ e.total }}
          </tspan>
        </text>
        <title>{{ e.name }} {{ label(e.chainage_m) }}：{{ entStateText(e) }}</title>
      </g>

      <!-- 道路与车道 -->
      <g>
        <rect :x="PAD_L" :y="laneTop" :width="PLOT_W" :height="roadH" rx="10" fill="#334155" />
        <rect :x="PAD_L" :y="laneTop" :width="PLOT_W" height="22" rx="10" fill="#3f4c63" />
        <g v-for="n in 2" :key="'sep' + n">
          <line :x1="PAD_L + 8" :x2="PAD_L + PLOT_W - 8"
                :y1="laneTop + n * (LANE_H + GAP) - GAP / 2"
                :y2="laneTop + n * (LANE_H + GAP) - GAP / 2"
                stroke="#e2e8f0" stroke-width="2" stroke-dasharray="14 12" />
        </g>
        <text v-for="ln in 3" :key="'ll' + ln" :x="PAD_L - 10"
              :y="laneTop + (ln - 1) * (LANE_H + GAP) + LANE_H / 2 + 4"
              text-anchor="end" font-size="12" font-weight="700" fill="#334155">{{ ln }}车道</text>
        <line :x1="PAD_L + PLOT_W - 150" :y1="laneTop - 14" :x2="PAD_L + PLOT_W - 70" :y2="laneTop - 14"
              stroke="#1d4ed8" stroke-width="2.4" marker-end="url(#arrow)" />
        <text :x="PAD_L + PLOT_W - 158" :y="laneTop - 10" text-anchor="end" font-size="11" fill="#1d4ed8" font-weight="700">
          {{ board?.road?.direction || '东行方向' }}
        </text>
      </g>

      <!-- 申请作业区 -->
      <g v-for="p in workPermits" :key="'work' + p.id" style="cursor:pointer"
         @click="$router.push(`/permits/${p.id}`)">
        <rect :x="x(p.work_start_m)" :y="laneY(p.lane_no)"
              :width="Math.max(3, x(p.work_end_m) - x(p.work_start_m))" :height="LANE_H"
              rx="5" :fill="workFill(p)" :stroke="workStroke(p)" stroke-width="1.6"
              :stroke-dasharray="p.status === 'submitted' ? '6 4' : null" />
        <text v-if="x(p.work_end_m) - x(p.work_start_m) > 46"
              :x="(x(p.work_start_m) + x(p.work_end_m)) / 2"
              :y="laneY(p.lane_no) + LANE_H / 2 + 4" text-anchor="middle"
              font-size="11.5" font-weight="800" :fill="p.status === 'submitted' ? '#92400e' : '#fff'">
          {{ shortCode(p.code) }} · {{ p.work_length_m }}m
        </text>
        <title>{{ p.code }} {{ p.title }}｜{{ p.status_label }}｜{{ p.work_start_label }}–{{ p.work_end_label }}</title>
      </g>

      <!-- 每份许可的组织后控制范围 -->
      <text :x="PAD_L" :y="permRowTop - 8" font-size="12" font-weight="700" fill="#334155">
        控制组织范围（精确端点 / 百米外包；细线为 150m 理论边界）
      </text>
      <g v-for="(p, idx) in revPermits" :key="'rev' + p.id" style="cursor:pointer"
         @click="$router.push(`/permits/${p.id}`)">
        <text :x="PAD_L - 8" :y="permRowTop + idx * ROW_PITCH + 14" text-anchor="end"
              font-size="10.5" font-weight="700" fill="#475569">{{ shortCode(p.code) }}</text>
        <rect :x="x(curRev(p).control_start_m)" :y="permRowTop + idx * ROW_PITCH"
              :width="Math.max(2, x(curRev(p).control_end_m) - x(curRev(p).control_start_m))"
              :height="ROW_H" rx="5" :fill="revFill(p)" :stroke="revStroke(p)" stroke-width="1.4" />
        <!-- 理论边界 -->
        <line :x1="x(curRev(p).theoretical_start_m)" :x2="x(curRev(p).theoretical_start_m)"
              :y1="permRowTop + idx * ROW_PITCH - 3" :y2="permRowTop + idx * ROW_PITCH + ROW_H + 3"
              stroke="#0f172a" stroke-width="1" />
        <line :x1="x(curRev(p).theoretical_end_m)" :x2="x(curRev(p).theoretical_end_m)"
              :y1="permRowTop + idx * ROW_PITCH - 3" :y2="permRowTop + idx * ROW_PITCH + ROW_H + 3"
              stroke="#0f172a" stroke-width="1" />
        <text :x="x(curRev(p).control_start_m) + 6" :y="permRowTop + idx * ROW_PITCH + 13"
              font-size="10" fill="#fff" font-weight="700">
          {{ p.strategy === 'unit100' ? '百米外包' : '精确分段' }} · {{ curRev(p).control_length_m }}m · R{{ p.current_revision }}
        </text>
        <title>{{ p.code }} 第{{ p.current_revision}}次修订（{{ p.strategy }}）：实际控制 {{ curRev(p).control_range?.map(label).join('–') }}，理论 {{ curRev(p).theoretical_start_m }}–{{ curRev(p).theoretical_end_m }}</title>
      </g>

      <!-- 原子引用区段 -->
      <text :x="PAD_L" :y="zoneTop - 9" font-size="12" font-weight="700" fill="#334155">
        原子控制区段与引用计数（紫色=多份申请共用，灰色=已解除）
      </text>
      <g v-for="z in board?.zones || []" :key="'zone' + z.id">
        <rect :x="x(z.start_m)" :y="zoneTop"
              :width="Math.max(2, x(z.end_m) - x(z.start_m))" :height="ZONE_H" rx="5"
              :fill="zoneFill(z)" :stroke="zoneStroke(z)" stroke-width="z.shared ? 2 : 1"
              :stroke-dasharray="z.status === 'released' ? '5 4' : null" />
        <text v-if="x(z.end_m) - x(z.start_m) > 40"
              :x="(x(z.start_m) + x(z.end_m)) / 2" :y="zoneTop + 12"
              text-anchor="middle" font-size="9.5" font-weight="800" :fill="zoneText(z)">
          {{ z.length_m }}m{{ z.shared ? ` ×${z.ref_count}引用` : '' }}
        </text>
        <text v-if="x(z.end_m) - x(z.start_m) > 70"
              :x="(x(z.start_m) + x(z.end_m)) / 2" :y="zoneTop + 23"
              text-anchor="middle" font-size="9" :fill="zoneText(z)">
          {{ z.status === 'released' ? '已解除' : z.refs.map(r => shortCode(r.code)).join('+') }}
        </text>
        <!-- 过窄的共享段放不下文字时，在上方显示引用数角标 -->
        <text v-if="z.shared && x(z.end_m) - x(z.start_m) <= 70"
              :x="(x(z.start_m) + x(z.end_m)) / 2" :y="zoneTop - 5"
              text-anchor="middle" font-size="11" font-weight="800" fill="#7e22ce">
          ⇄{{ z.ref_count }}
        </text>
        <title>{{ z.start_label }}–{{ z.end_label }}（{{ z.length_m }}m）{{ z.shared ? '共用区段' : '' }}
引用：{{ z.refs.map(r => `${r.code} R${r.revision_no ?? '?'} [${r.status_label || ''}]`).join('；') || '无有效引用' }}</title>
      </g>

      <!-- 图例 -->
      <g :transform="`translate(${PAD_L}, ${legendY})`" font-size="11.5" fill="#334155">
        <rect x="0" y="-11" width="16" height="12" rx="3" fill="url(#hatch-red)" /><text x="22" y="0">施工作业/封闭车道</text>
        <rect x="150" y="-11" width="16" height="12" rx="3" fill="#fde68a" stroke="#d97706" stroke-dasharray="4 3" /><text x="172" y="0">待批准申请</text>
        <rect x="270" y="-11" width="16" height="12" rx="3" fill="#2563eb" /><text x="292" y="0">独占控制区段（生效中）</text>
        <rect x="450" y="-11" width="16" height="12" rx="3" fill="#7c3aed" /><text x="472" y="0">共享防护（引用计数≥2）</text>
        <rect x="630" y="-11" width="16" height="12" rx="3" fill="#f59e0b" /><text x="652" y="0">布控确认中（尚未全部生效）</text>
        <rect x="830" y="-11" width="16" height="12" rx="3" fill="#e2e8f0" stroke="#94a3b8" stroke-dasharray="4 3" /><text x="852" y="0">已解除区段</text>
        <path d="M1010,-12 L1022,-12 L1016,-2 Z" fill="#16a34a" /><text x="1028" y="0">入口已确认</text>
        <path d="M0,14 L12,14 L6,24 Z" fill="#dc2626" transform="translate(0,2)" /><text x="22" y="28">入口告知未完成</text>
        <path d="M150,16 L162,16 L156,26 Z" fill="#94a3b8" /><text x="172" y="28">入口不在实际控制范围</text>
      </g>
    </svg>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ board: { type: Object, default: null } })

const W = 1200
const PAD_L = 64
const PAD_R = 36
const PLOT_W = W - PAD_L - PAD_R
const ROAD_LEN = 6000
const LANE_H = 34
const GAP = 6
const laneTop = 134
const roadH = LANE_H * 3 + GAP * 2
const ROW_H = 18
const ROW_PITCH = 25
const ZONE_H = 27

const x = (m) => PAD_L + (Math.max(0, Math.min(ROAD_LEN, m)) / ROAD_LEN) * PLOT_W
const label = (m) => `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}`
const shortCode = (c) => (c ? c.replace('YG-2026-', '#').replace('YG-', '') : c)

const majorTicks = Array.from({ length: 7 }, (_, i) => i * 1000)
const minorTicks = Array.from({ length: 61 }, (_, i) => i * 100).filter((m) => m % 1000 !== 0)

const laneY = (ln) => laneTop + (ln - 1) * (LANE_H + GAP)

const workPermits = computed(() =>
  (props.board?.permits || []).filter((p) => !['rejected', 'draft'].includes(p.status))
)

const revPermits = computed(() =>
  (props.board?.permits || []).filter((p) => p.current_revision > 0 && curRev(p))
)

function curRev(p) {
  return p.revisions?.find((r) => r.revision_no === p.current_revision) || p.revisions?.at(-1)
}

const permRowTop = computed(() => laneTop + roadH + 30)
const zoneTop = computed(() => permRowTop.value + revPermits.value.length * ROW_PITCH + 14)
const legendY = computed(() => zoneTop.value + 46)
const H = computed(() => legendY.value + 44)

function workFill(p) {
  if (p.status === 'active') return 'url(#hatch-red)'
  if (p.status === 'revoked') return 'url(#hatch-revoked)'
  if (p.status === 'submitted') return 'url(#hatch-amber)'
  if (p.status === 'opened') return '#bbf7d0'
  if (p.status === 'withdrawn') return '#c4b5fd'
  return '#94a3b8'
}
function workStroke(p) {
  return {
    active: '#991b1b', revoked: '#7f1d1d', submitted: '#b45309',
    approved: '#1d4ed8', withdrawn: '#6d28d9', opened: '#15803d',
  }[p.status] || '#64748b'
}
function revFill(p) {
  if (p.status === 'opened') return '#86efac'
  if (p.status === 'revoked') return 'url(#hatch-revoked)'
  if (p.status === 'withdrawn') return '#8b5cf6'
  return '#2563eb'
}
function revStroke(p) {
  return { opened: '#15803d', revoked: '#7f1d1d', withdrawn: '#6d28d9' }[p.status] || '#1e3a8a'
}
function zoneFill(z) {
  if (z.status === 'released') return '#e2e8f0'
  if (!z.actually_controlled) return '#fbbf24'
  return z.shared ? '#7c3aed' : '#ea580c'
}
function zoneStroke(z) {
  if (z.status === 'released') return '#94a3b8'
  if (!z.actually_controlled) return '#b45309'
  return z.shared ? '#581c87' : '#9a3412'
}
function zoneText(z) {
  if (z.status === 'released') return '#64748b'
  return '#ffffff'
}

// ---------------- 入口确认状态与防重叠标签层级
const entranceLayout = computed(() => {
  const entrances = props.board?.entrances || []
  const levels = []
  return entrances.map((e) => {
    const st = entState(e.id)
    // 单行：中文名约 10.5px/字，附加桩号与计数约 78px
    const width = [...e.name].length * 10.5 + 86
    const left = x(e.chainage_m) - width / 2
    const right = x(e.chainage_m) + width / 2
    let level = 0
    while (levels[level] !== undefined && levels[level] > left - 8) level++
    levels[level] = right
    return { ...e, ...st, level: Math.min(level, 4) }
  })
})

function entItems(entranceId) {
  const out = []
  for (const p of props.board?.permits || []) {
    for (const it of p.items || []) {
      if (it.entrance?.id === entranceId) out.push(it)
    }
  }
  return out
}
function entState(id) {
  const items = entItems(id)
  if (!items.length) return { state: 'idle', done: 0, total: 0 }
  const doneStatus = ['confirmed', 'removed']
  const done = items.filter((i) => doneStatus.includes(i.status)).length
  let state = 'ok'
  if (done < items.length) state = items.some((i) => i.status === 'failed') ? 'bad' : 'wait'
  return { state, done, total: items.length }
}
function entColor(s) {
  return { ok: '#16a34a', wait: '#dc2626', bad: '#991b1b', idle: '#94a3b8' }[s] || '#94a3b8'
}
function entStateText(e) {
  if (!e.total) return '不在任何已组织的实际控制范围内，无需告知确认'
  return `告知确认 ${e.done}/${e.total}：` + ({
    ok: '全部确认生效', wait: '尚有入口告知未确认，班组不能开工', bad: '存在被拒绝的告知项，需要重新处置',
  }[e.state] || '')
}
</script>
