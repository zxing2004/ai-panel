<script setup>
import { ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { api } from '../api'
import { loadSession, resetSession } from '../session'

const router = useRouter()
const route = useRoute()
const username = ref('admin')
const password = ref('')
const loading = ref(false)
const error = ref('')

async function submit() {
  if (!username.value || !password.value) {
    error.value = '请输入用户名与密码'
    return
  }
  loading.value = true
  error.value = ''
  try {
    await api.login(username.value, password.value)
    // 登录页初次加载时 /me 必然失败，会话会被缓存为“未登录”。
    // 此处必须清掉缓存再强制拉取，否则后续守卫复用失效状态，管理员会被当成只读。
    resetSession()
    await loadSession(true)
    router.push(route.query.next || '/')
  } catch (e) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="panel">
      <div class="left">
        <div class="mark"><span></span></div>
        <h2>AI 服务面板</h2>
        <p class="muted">安装、卸载、跳转与资源评估，统一在这台服务器上完成。</p>
        <ul>
          <li>识别 GPU 与实际可用显存</li>
          <li>按压力等级推荐可装服务</li>
          <li>原生与 Docker 双路径部署</li>
        </ul>
      </div>

      <form class="right" @submit.prevent="submit">
        <h3>登录</h3>
        <div class="field">
          <label>用户名</label>
          <input v-model="username" type="text" autocomplete="username" />
        </div>
        <div class="field">
          <label>密码</label>
          <input v-model="password" type="password" autocomplete="current-password" placeholder="初始密码见部署文档" />
        </div>
        <p v-if="error" class="err">{{ error }}</p>
        <button class="btn btn-primary" type="submit" :disabled="loading">
          {{ loading ? '登录中…' : '进入面板' }}
        </button>
        <p class="hint faint">首次登录后请立即修改默认密码</p>
      </form>
    </div>
  </div>
</template>

<style scoped>
.page {
  min-height: 100vh; display: grid; place-items: center;
  background: var(--paper);
  padding: 24px;
}
.panel {
  display: grid; grid-template-columns: 1.05fr 1fr;
  width: min(880px, 100%);
  background: var(--white);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
  overflow: hidden;
}
.left {
  background: var(--dark); color: var(--paper);
  padding: 40px 36px; display: flex; flex-direction: column; gap: 14px;
}
.mark {
  width: 34px; height: 34px; border-radius: 10px;
  background: var(--dark-4); border: 1px solid var(--jade-line);
  display: grid; place-items: center; margin-bottom: 8px;
}
.mark span { width: 11px; height: 11px; border-radius: 50%; background: var(--jade); box-shadow: 0 0 0 5px var(--jade-soft); }
.left h2 { color: #fff; font-size: 22px; }
.left p { color: #9aa79d; font-size: 14px; line-height: 1.6; }
.left ul { margin: 10px 0 0; padding-left: 18px; color: #b9c5bd; font-size: 13px; line-height: 2; }

.right { padding: 40px 36px; display: flex; flex-direction: column; gap: 16px; }
.right h3 { font-size: 18px; margin-bottom: 4px; }
.err { color: var(--red); font-size: 13px; }
.hint { font-size: 12px; }
.btn-primary { justify-content: center; margin-top: 4px; }

@media (max-width: 720px) {
  .panel { grid-template-columns: 1fr; }
  .left { padding: 28px 24px; }
  .right { padding: 28px 24px; }
}
</style>
