<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-head">
        <div class="logo">⛑</div>
        <h1>高速养护占道作业协同平台</h1>
        <p>申请审批 · 现场布控 · 人员进退场 · 联合防护引用 · 通车复核</p>
        <p class="muted small">道路 / 入口 / 规则 / 控制设备均为虚构模拟，不连接真实交通设施</p>
      </div>

      <div class="field">
        <label>账号</label>
        <input class="input" v-model="username" placeholder="用户名" @keyup.enter="submit" />
      </div>
      <div class="field">
        <label>密码</label>
        <input class="input" type="password" v-model="password" placeholder="密码" @keyup.enter="submit" />
      </div>
      <button class="btn primary" style="width:100%;justify-content:center;padding:10px" :disabled="loading" @click="submit">
        {{ loading ? '登录中…' : '登 录' }}
      </button>
      <div v-if="error" class="alert red" style="margin-top:12px">{{ error }}</div>

      <div class="divider"></div>
      <div class="small muted" style="margin-bottom:8px">测试账号（密码均为 <code>test1234</code>），点击快速填充：</div>
      <div class="accts">
        <button v-for="a in accounts" :key="a.u" class="acct" @click="quick(a.u)">
          <b>{{ a.label }}</b>
          <span>{{ a.u }}</span>
        </button>
      </div>
    </div>
    <div class="legend-side">
      <div class="ls-card">
        <h3>题目算例</h3>
        <p>A：K2+000–K2+400 一车道 · 防护 K1+850–K2+550</p>
        <p>B：K2+600–K2+900 一车道 · 防护 K2+450–K3+050</p>
        <div class="row" style="gap:14px;margin-top:8px">
          <span class="tag blue">精确分段联合 1200m</span>
          <span class="tag amber">百米外包联合 1300m</span>
        </div>
        <p class="small muted" style="margin-top:10px">
          K1+820 入口：精确策略不纳入告知清单；外包到 K1+800 后必须告知并逐项确认。
        </p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api.js'
import { setAuth } from '../store.js'

const router = useRouter()
const username = ref('dispatcher')
const password = ref('test1234')
const loading = ref(false)
const error = ref('')

const accounts = [
  { u: 'dispatcher', label: '调度员 周敏' },
  { u: 'field', label: '现场员 石磊' },
  { u: 'crew', label: '班组长 王强（一班）' },
  { u: 'crew3', label: '班组长 陈丽（三班）' },
  { u: 'reviewer', label: '复核员 郑衡' },
]

function quick(u) {
  username.value = u
  password.value = 'test1234'
}

async function submit() {
  loading.value = true
  error.value = ''
  try {
    const { data } = await api.post('/api/auth/login', {
      username: username.value,
      password: password.value,
    })
    setAuth(data.token, data.user)
    router.push('/dashboard')
  } catch (e) {
    error.value = e.response?.data?.detail || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh; display: grid; grid-template-columns: 1.1fr .9fr; gap: 40px;
  align-items: center; padding: 40px 6vw;
  background: radial-gradient(1200px 600px at 80% -10%, #1e3a8a 0%, #0f172a 55%);
}
.login-card {
  background: #fff; border-radius: 20px; padding: 34px 36px; box-shadow: 0 30px 80px rgba(0,0,0,.35);
  max-width: 460px; width: 100%; justify-self: end;
}
.login-head { text-align: center; margin-bottom: 18px; }
.login-head h1 { font-size: 21px; margin: 10px 0 6px; }
.login-head p { margin: 2px 0; font-size: 13px; color: var(--ink-2); }
.logo {
  width: 56px; height: 56px; margin: 0 auto; border-radius: 16px; background: var(--primary);
  color: #fff; display: grid; place-items: center; font-size: 28px;
}
.accts { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
.acct {
  text-align: left; border: 1px solid var(--line); background: #f8fafc; border-radius: 10px;
  padding: 8px 11px; cursor: pointer; display: flex; flex-direction: column; gap: 1px;
}
.acct:hover { border-color: var(--primary); background: #eff6ff; }
.acct b { font-size: 12.5px; }
.acct span { font-size: 11.5px; color: var(--muted); }
.legend-side { color: #e2e8f0; }
.ls-card { background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.16); border-radius: 18px; padding: 26px; backdrop-filter: blur(6px); }
.ls-card h3 { color: #fff; }
.ls-card p { font-size: 14px; }
@media (max-width: 900px) {
  .login-page { grid-template-columns: 1fr; padding: 24px; }
  .login-card { justify-self: stretch; margin: 0 auto; }
  .legend-side { display: none; }
}
</style>
