<template>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="logo">⛑</div>
        <div>
          <div class="brand-title">云岭高速养护协同</div>
          <div class="brand-sub">占道申请 · 布控 · 进退场 · 通车确认</div>
        </div>
      </div>
      <nav class="nav">
        <router-link to="/dashboard">📊 路段总览</router-link>
        <router-link to="/permits">📝 占道申请与审批</router-link>
        <router-link to="/field">🚧 现场布控确认</router-link>
        <router-link to="/crew">👷 班组进退场</router-link>
        <router-link to="/review">✅ 复核通车</router-link>
        <router-link to="/direction">🔀 方向切换办理</router-link>
        <router-link to="/simulator">📡 布控模拟器</router-link>
      </nav>
      <div class="side-foot">
        <div class="alert blue" style="margin:0">
          道路、桩号、入口与设备均为<b>虚构模拟资料</b>，不连接真实交通设施。
        </div>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div class="row">
          <span class="tag blue dot">{{ user?.role_label }}</span>
          <strong>{{ user?.display_name }}</strong>
          <span class="muted small">账号 {{ user?.username }}</span>
        </div>
        <div class="row">
          <span class="muted small" v-if="boardStore.lastAt">
            态势刷新 {{ boardStore.lastAt.toLocaleTimeString() }}（2.5s 轮询）
          </span>
          <button class="btn sm" @click="refreshBoard(false)">立即刷新</button>
          <button class="btn sm" @click="onReset" v-if="user?.role === 'dispatcher'">重置演示数据</button>
          <button class="btn sm" @click="onLogout">退出登录</button>
        </div>
      </header>
      <main class="content">
        <router-view />
      </main>
    </div>

    <div class="toast-wrap">
      <div v-for="t in toasts" :key="t.id" class="toast" :class="t.type" @click="dismiss(t.id)">
        {{ t.message }}
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { session, logout, boardStore, startPolling, stopPolling, refreshBoard } from './store.js'
import { toasts, dismiss, toast } from './toast.js'
import api from './api.js'

const user = session.user
const router = useRouter()

onMounted(startPolling)
onUnmounted(stopPolling)

function onLogout() {
  logout()
  stopPolling()
  router.push('/login')
}

async function onReset() {
  if (!confirm('确定清空当前数据并恢复到初始演示场景？')) return
  try {
    await api.post('/api/admin/reset-demo')
    toast('演示数据已重置', 'success')
    await refreshBoard(false)
  } catch (e) {
    toast('重置失败：' + (e.response?.data?.detail || e.message), 'error')
  }
}
</script>

<style scoped>
.shell { display: flex; min-height: 100vh; }
.sidebar {
  width: 236px; flex: none; background: #0f172a; color: #cbd5e1;
  display: flex; flex-direction: column; padding: 18px 14px; position: sticky; top: 0; height: 100vh;
}
.brand { display: flex; gap: 10px; align-items: center; margin-bottom: 22px; }
.logo {
  width: 40px; height: 40px; border-radius: 11px; background: #1d4ed8; color: #fff;
  display: grid; place-items: center; font-size: 21px; flex: none;
}
.brand-title { color: #f8fafc; font-weight: 800; font-size: 15px; }
.brand-sub { font-size: 11px; color: #94a3b8; margin-top: 2px; }
.nav { display: flex; flex-direction: column; gap: 4px; }
.nav a {
  color: #cbd5e1; padding: 10px 12px; border-radius: 9px; font-size: 14px;
  display: flex; align-items: center; gap: 8px;
}
.nav a:hover { background: #1e293b; color: #fff; }
.nav a.router-link-active { background: #1d4ed8; color: #fff; font-weight: 600; }
.side-foot { margin-top: auto; padding-top: 14px; }
.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  height: 58px; background: #fff; border-bottom: 1px solid var(--line);
  display: flex; align-items: center; justify-content: space-between;
  padding: 0 22px; position: sticky; top: 0; z-index: 40; gap: 10px; flex-wrap: wrap;
}
.content { padding: 20px 22px 60px; max-width: 1500px; width: 100%; margin: 0 auto; }
@media (max-width: 900px) {
  .shell { flex-direction: column; }
  .sidebar { width: 100%; height: auto; position: static; }
  .nav { flex-direction: row; flex-wrap: wrap; }
}
</style>
