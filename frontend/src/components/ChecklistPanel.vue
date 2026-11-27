<template>
  <div>
    <div v-for="it in permit.items" :key="it.id" class="checklist-item" :class="it.status">
      <div class="check" :class="iconClass(it.status)">{{ iconText(it.status) }}</div>
      <div class="body">
        <div class="row">
          <span class="tag" :class="catColor(it.category)">{{ it.category_label }}</span>
          <span class="name">{{ it.name }}</span>
          <span v-if="it.device?.unit_code" class="tag blue">{{ it.device.unit_code }} 单元</span>
        </div>
        <div class="small muted" style="margin:3px 0">{{ it.detail }}</div>
        <div v-if="it.confirmed_by_name" class="small" style="color:var(--green)">
          ✓ {{ it.confirmed_by_name }} 于 {{ fmt(it.confirmed_at) }} 确认<span v-if="it.confirm_note">：{{ it.confirm_note }}</span>
        </div>
        <div class="row" style="margin-top:7px">
          <button class="btn sm primary" :disabled="busy===it.id || !canOperate" @click="dispatch(it)">
            下发布控指令
          </button>
          <button class="btn sm success" :disabled="busy===it.id || !canOperate" @click="manualConfirm(it)">
            现场逐项确认
          </button>
          <template v-if="latestPendingCommand(it)">
            <button class="btn sm" :disabled="busy===it.id" @click="respond(latestPendingCommand(it), 'confirmed')">
              模拟器回“确认生效”
            </button>
            <button class="btn sm danger" :disabled="busy===it.id" @click="respond(latestPendingCommand(it), 'rejected')">
              模拟器回“拒绝”
            </button>
          </template>
          <span class="spacer"></span>
          <label class="small muted">模拟器：</label>
          <select class="input sm-input" :value="it.device?.sim_mode" @change="setMode(it, $event.target.value)">
            <option value="auto_success">自动成功</option>
            <option value="auto_reject">自动拒绝</option>
            <option value="manual">人工触发</option>
          </select>
          <input class="input sm-delay" type="number" min="0" max="30" step="0.2"
                 :value="it.device?.sim_delay_seconds"
                 @change="setDelay(it, $event.target.value)" title="自动回执延迟秒数" />
          <span class="small muted">秒</span>
        </div>
      </div>
    </div>
    <div v-if="!permit.items?.length" class="muted small">批准后生成布控清单。</div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import api from '../api.js'
import { refreshBoard } from '../store.js'
import { toast } from '../toast.js'

const props = defineProps({ permit: Object, canOperate: { type: Boolean, default: true } })
const busy = ref(null)

function fmt(s) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : '' }
function iconClass(st) { return st === 'confirmed' ? 'ok' : st === 'failed' ? 'bad' : 'wait' }
function iconText(st) { return st === 'confirmed' ? '✓' : st === 'failed' ? '!' : '…' }
function catColor(c) { return { warning: 'amber', isolation: 'blue', entrance_notice: 'purple' }[c] || '' }

// 从全局 board 取该条目最近的 pending 指令
import { boardStore } from '../store.js'
function latestPendingCommand(item) {
  return (boardStore.board?.commands || []).find(
    (c) => c.item_id === item.id && c.status === 'pending' && c.action === 'deploy'
  )
}

async function dispatch(it) {
  busy.value = it.id
  try {
    await api.post(`/api/items/${it.id}/dispatch`)
    toast('布控指令已下发，可在模拟器中设置延迟/拒绝', 'success')
    await refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail?.message || e.response?.data?.detail || e.message, 'error', 7000) }
  finally { busy.value = null }
}

async function manualConfirm(it) {
  busy.value = it.id
  try {
    await api.post(`/api/items/${it.id}/confirm`, { note: '现场逐项核对：警示/隔离/入口告知到位' })
    toast('已逐项确认', 'success')
    await refreshBoard(false)
  } catch (e) { toast(e.response?.data?.detail?.message || e.message, 'error') }
  finally { busy.value = null }
}

async function respond(cmd, result) {
  busy.value = cmd.item_id
  try {
    await api.post(`/api/simulator/commands/${cmd.id}/respond`, { result, delay_seconds: 0 })
    toast(result === 'confirmed' ? '模拟器已回确认生效' : '模拟器已回拒绝，可重新下发', result === 'confirmed' ? 'success' : 'error')
    await refreshBoard(false)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = null }
}

async function setMode(it, mode) {
  if (!it.device) return
  await api.put(`/api/simulator/devices/${it.device.id}/config`, { sim_mode: mode })
  toast('模拟器模式已更新')
  refreshBoard(false)
}
async function setDelay(it, v) {
  if (!it.device) return
  await api.put(`/api/simulator/devices/${it.device.id}/config`, { sim_delay_seconds: Number(v) })
  refreshBoard(false)
}
</script>

<style scoped>
.sm-input { width: 108px; padding: 4px 8px; font-size: 12px; }
.sm-delay { width: 64px; padding: 4px 8px; font-size: 12px; }
</style>
