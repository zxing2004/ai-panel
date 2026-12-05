<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from './api'
import { loadSession, resetSession, roleLabel, session } from './session'
import { osBadge } from './utils'

const route = useRoute()
const router = useRouter()
const isLogin = computed(() => route.path === '/login')

const sysInfo = ref({ os_name: '', arch: '', kernel: '', hostname: '' })
const osLabel = computed(() => osBadge(sysInfo.value.os_name, sysInfo.value.arch))
const osTitle = computed(() => {
  const { os_name, kernel, hostname } = sysInfo.value
  return [hostname, os_name, kernel && `kernel ${kernel}`].filter(Boolean).join(' · ')
})

const runningTasks = ref([])

/** 全局任务指示：有安装任务在跑时，任何页面都能看到进度入口 */
async function loadRunningTasks() {
  if (isLogin.value || !session.isAdmin) return
  try {
    const d = await api.tasks(20)
    runningTasks.value = (d.items || []).filter(t => t.status === 'running' || t.status === 'pending')
  } catch { runningTasks.value = [] }
}

async function loadSystem() {
  if (isLogin.value) return
  try {
    const s = await api.systemStatus()
    sysInfo.value = {
      os_name: s.os_name || '', arch: s.arch || '',
      kernel: s.kernel || '', hostname: s.hostname || '',
    }
  } catch { /* 读取失败不阻塞界面 */ }
}

// admin: true 的入口仅管理员可见
const NAV = [
  { path: '/', label: '概览' },
  { path: '/store', label: '服务商店' },
  { path: '/services', label: '我的服务' },
  { path: '/tasks', label: '任务中心', admin: true },
  { path: '/health', label: '自检与纳管', admin: true },
  { path: '/env', label: '环境配置' },
  { path: '/tuning', label: '环境调优', admin: true },
  { path: '/docker', label: 'Docker 环境', admin: true },
]

const nav = computed(() => NAV.filter(n => !n.admin || session.isAdmin))

async function logout() {
  await api.logout().catch(() => {})
  resetSession()
  router.push('/login')
}

onMounted(async () => {
  await loadSession(true)
  await loadSystem()
  await loadRunningTasks()
  setInterval(loadRunningTasks, 4000)
})
router.afterEach(async (to) => {
  if (to.meta?.public) return
  await loadSession()
  await loadSystem()
})
</script>

<template>
  <router-view v-if="isLogin" />

  <div v-else class="shell">
    <aside class="side">
      <div class="brand">
        <div class="mark"><span></span></div>
        <div class="brand-txt">
          <strong>AI 服务面板</strong>
          <small :title="osTitle">{{ osLabel }}</small>
        </div>
      </div>

      <nav class="nav">
        <router-link
          v-for="n in nav" :key="n.path" :to="n.path"
          class="nav-item" :class="{ active: route.path === n.path }">
          <span class="dot"></span>{{ n.label }}
        </router-link>
      </nav>

      <div class="side-foot">
        <div class="who" v-if="session.username">
          <span class="avatar">{{ session.username.slice(0, 1).toUpperCase() }}</span>
          <span class="mono">{{ session.username }}</span>
          <span class="badge" :class="session.isAdmin ? 'badge-jade' : 'badge-gray'">
            {{ roleLabel(session.role) }}
          </span>
        </div>
        <button class="btn btn-sm logout" @click="logout">退出</button>
      </div>
    </aside>

    <main class="main">
      <header class="topbar">
        <h1>{{ route.meta.title }}</h1>
        <div class="row">
          <router-link v-if="runningTasks.length" to="/tasks" class="task-pill">
            <span class="spin"></span>
            {{ runningTasks.length }} 个任务进行中
          </router-link>
          <a v-if="session.isAdmin" class="btn btn-sm" href="/docs" target="_blank" rel="noopener">API 文档</a>
        </div>
      </header>
      <div class="content">
        <router-view />
      </div>
    </main>
  </div>
</template>

<style scoped>
.shell { display: flex; min-height: 100vh; }

.side {
  width: var(--sidebar-w); flex: 0 0 var(--sidebar-w);
  background: var(--dark); color: var(--paper);
  display: flex; flex-direction: column;
  padding: 22px 16px; gap: 26px;
  position: sticky; top: 0; height: 100vh;
}

.brand { display: flex; align-items: center; gap: 10px; padding: 0 6px; }
.mark {
  width: 30px; height: 30px; border-radius: 9px;
  background: var(--dark-4); display: grid; place-items: center;
  border: 1px solid var(--jade-line);
}
.mark span {
  width: 10px; height: 10px; border-radius: 50%;
  background: var(--jade); box-shadow: 0 0 0 4px var(--jade-soft);
}
.brand-txt { display: flex; flex-direction: column; line-height: 1.25; min-width: 0; }
.brand-txt strong { font-size: 14px; font-weight: 600; color: #fff; white-space: nowrap; }
.brand-txt small {
  font-size: 11px; color: var(--faint);
  max-width: 158px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis;
}

.nav { display: flex; flex-direction: column; gap: 2px; flex: 1; }
.nav-item {
  display: flex; align-items: center; gap: 10px;
  padding: 10px 12px; border-radius: var(--radius-sm);
  color: #a9b5ad; font-size: 14px; transition: all .16s var(--ease);
  white-space: nowrap; flex: none;
}
.nav-item:hover { background: var(--dark-3); color: var(--paper-2); }
.nav-item.active { background: var(--dark-4); color: #fff; }
.nav-item .dot {
  width: 5px; height: 5px; border-radius: 50%;
  background: #4a5a52; transition: background .16s var(--ease);
}
.nav-item.active .dot { background: var(--jade); }

.side-foot { display: flex; flex-direction: column; gap: 10px; }
.who { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #9aa79d; flex-wrap: wrap; }
.avatar {
  width: 24px; height: 24px; border-radius: 50%;
  background: var(--jade-soft); color: var(--jade);
  display: grid; place-items: center; font-size: 11px; font-weight: 600;
}
.task-pill {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 5px 12px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent-2);
  font-size: 12.5px; font-weight: 500;
  border: 1px solid #cfe6dc;
}
.spin {
  width: 9px; height: 9px; border-radius: 50%;
  border: 1.5px solid var(--accent); border-right-color: transparent;
  animation: spin .8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

.logout {
  background: transparent; border-color: #2a352f; color: #9aa79d;
  justify-content: center;
}
.logout:hover { color: #fff; border-color: #3c4a43; }

.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  height: var(--header-h); padding: 0 32px;
  display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid var(--line);
  background: var(--paper-2);
  position: sticky; top: 0; z-index: 10;
}
.content { padding: 28px 32px 48px; flex: 1; }

@media (max-width: 860px) {
  .shell { flex-direction: column; }

  /* 顶栏改为横向滚动条：品牌、导航、账号三段都不压缩，
     否则导航项会被挤成单字竖排（实测 800px 宽度下出现） */
  .side {
    width: 100%; flex: none; height: auto; position: static;
    flex-direction: row; align-items: center;
    padding: 10px 14px; gap: 14px;
    overflow-x: auto; overflow-y: hidden;
    scrollbar-width: none;
  }
  .side::-webkit-scrollbar { display: none; }

  .brand { flex: none; }
  .brand-txt small { display: none; }

  .nav { flex-direction: row; flex: none; gap: 4px; }
  .nav-item { padding: 8px 12px; }

  .side-foot { flex-direction: row; align-items: center; flex: none; margin-left: auto; }
  .who { flex-wrap: nowrap; }

  .content { padding: 18px 16px 40px; }
  .topbar { padding: 0 16px; height: 56px; }
  .topbar h1 { font-size: 20px; }
}

@media (max-width: 520px) {
  .who .mono { display: none; }
  .who .badge { display: none; }
}
</style>
