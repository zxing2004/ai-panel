<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { session } from '../session'
import ServiceLogo from '../components/ServiceLogo.vue'

const items = ref([])
const loading = ref(true)
const error = ref('')
const toast = ref('')
const busy = ref('')
const updates = ref({})        // service_id -> 更新信息
const scanning = ref(false)
const upgrading = ref({})      // service_id -> 进度
let pollTimer = null

const CAT_LABEL = {
  llm: '语言', agent: 'Agent', image: '图像', video: '视频',
  music: '音乐', speech: '语音', search: '检索', ui: '界面', infra: '基础设施',
}

const running = computed(() => items.value.filter(i => i.running).length)
const catLabel = (c) => CAT_LABEL[c] || c || '服务'
const methodLabel = (m) => (m === 'docker' ? 'Docker' : m === 'external' ? '外部接入' : '原生')

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 3600)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const d = await api.myServices()
    items.value = d.items
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
  await loadUpdates()
}

async function loadUpdates() {
  if (!session.isAdmin) return
  try {
    const d = await api.updates()
    const map = {}
    for (const u of (d.items || [])) map[u.service_id] = u
    updates.value = map
  } catch { updates.value = {} }
}

/** 主动检查更新：并发探测全部服务 */
async function scanUpdates() {
  scanning.value = true
  try {
    const d = await api.updatesScan()
    await loadUpdates()
    const n = (d.items || []).filter(i => i.update_available).length
    flash(n ? `检测完成：${n} 个服务有可用更新` : '检测完成：所有服务均为最新')
  } catch (e) {
    flash('检测失败：' + e.message)
  } finally {
    scanning.value = false
  }
}

/** 触发升级并跟踪任务进度 */
async function doUpgrade(s) {
  if (!confirm(`将把 ${s.name} 升级到最新版本，期间服务会短暂重启。继续？`)) return
  try {
    const r = await api.upgrade(s.id)
    upgrading.value = { ...upgrading.value, [s.id]: { progress: 1, taskId: r.task_id } }
    flash(`已开始升级 ${s.name}`)
    pollUpgrade(s.id, r.task_id)
    await load()
  } catch (e) {
    flash('升级失败：' + e.message)
  }
}

function pollUpgrade(sid, tid) {
  const tick = async () => {
    try {
      const t = await api.task(tid)
      const st = t.status
      if (st === 'running' || st === 'pending') {
        upgrading.value = { ...upgrading.value, [sid]: { progress: t.progress || 1, taskId: tid } }
        pollTimer = setTimeout(tick, 2000)
        return
      }
      const { [sid]: _drop, ...rest } = upgrading.value
      upgrading.value = rest
      if (st === 'success') flash(`${sid} 升级完成`)
      else flash(`升级失败：${t.message || '请查看任务日志'}`)
      await load()
      await loadUpdates()
    } catch { /* 轮询失败静默，用户可手动刷新 */ }
  }
  tick()
}

async function toggleAuto(s) {
  const next = !(updates.value[s.id]?.auto_upgrade)
  try {
    await api.setAutoUpgrade(s.id, next)
    flash(next ? `${s.name} 已开启自动升级` : `${s.name} 已关闭自动升级`)
    await loadUpdates()
  } catch (e) {
    flash('设置失败：' + e.message)
  }
}

async function doAction(s, action) {
  busy.value = s.id
  try {
    await api.action(s.id, action)
    flash(`${s.name} 已${action === 'start' ? '启动' : action === 'stop' ? '停止' : '重启'}`)
    await load()
  } catch (e) {
    flash('操作失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

async function doUninstall(s) {
  if (!confirm(`确认卸载「${s.name}」？将移除虚拟环境、应用目录与 systemd 单元。`)) return
  busy.value = s.id
  try {
    await api.uninstall(s.id)
    flash(`已提交卸载任务：${s.name}`)
    await load()
  } catch (e) {
    flash('卸载失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="card toast">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <div class="between">
      <p class="muted">
        已安装 {{ items.length }} 项
        <span v-if="items.length" class="chip chip-live">{{ running }} 运行中</span>
      </p>
      <div class="row">
        <button v-if="session.isAdmin" class="btn btn-sm" @click="scanUpdates" :disabled="scanning">
          {{ scanning ? '检测中…' : '检查更新' }}
        </button>
        <button class="btn btn-sm" @click="load" :disabled="loading">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
        <router-link v-if="session.isAdmin" class="btn btn-primary btn-sm" to="/store">去商店</router-link>
      </div>
    </div>

    <div v-if="!items.length && !loading" class="card empty">
      <p>还没有已安装的服务。</p>
      <p class="faint" v-if="session.isAdmin">
        去 <router-link to="/store">服务商店</router-link> 挑选，或在「自检与纳管」里导入已有服务。
      </p>
      <p class="faint" v-else>等待管理员安装后，这里会出现可用入口。</p>
    </div>

    <div class="grid list">
      <article v-for="s in items" :key="s.id" class="card svc">
        <header class="svc-head">
          <ServiceLogo :id="s.id" :name="s.name" :size="40" />
          <div class="svc-ident">
            <h3 :title="s.name">{{ s.name }}</h3>
            <p class="svc-desc" :title="s.description">{{ s.description }}</p>
          </div>
          <span class="chip" :class="s.library_only ? 'chip-lib' : (s.running ? 'chip-live' : 'chip-off')">
            {{ s.library_only ? '库/工具' : (s.running ? '运行中' : '已停止') }}
          </span>
        </header>

        <p class="svc-specs">
          <span>{{ catLabel(s.category) }}</span>
          <span v-if="s.port" class="mono">:{{ s.port }}</span>
          <span>{{ methodLabel(s.method) }}</span>
          <span v-if="updates[s.id]?.installed_version" class="mono">
            {{ updates[s.id].kind === 'git' ? 'v' + updates[s.id].installed_version : updates[s.id].installed_version }}
          </span>
        </p>

        <div v-if="session.isAdmin && updates[s.id]" class="update-row">
          <template v-if="upgrading[s.id]">
            <div class="pbar"><i :style="{ width: (upgrading[s.id].progress || 1) + '%' }"></i></div>
            <span class="faint tiny">升级中 {{ upgrading[s.id].progress || 0 }}%
              · <router-link to="/tasks">日志</router-link></span>
          </template>
          <template v-else-if="!updates[s.id].supported">
            <span class="faint tiny">{{ updates[s.id].detail || '不支持自动检查' }}</span>
          </template>
          <template v-else-if="updates[s.id].update_available">
            <span v-if="updates[s.id].kind === 'git'" class="chip chip-up">可更新</span>
            <span v-if="updates[s.id].kind === 'git'" class="faint tiny mono">
              {{ updates[s.id].installed_version }} → {{ updates[s.id].latest_version }}
            </span>
            <span v-else class="faint tiny">{{ updates[s.id].latest_version }}</span>
            <button class="btn btn-sm" :disabled="!!busy" @click="doUpgrade(s)">升级</button>
            <label class="auto-toggle" :title="'自动升级'">
              <input type="checkbox" :checked="updates[s.id].auto_upgrade" @change="toggleAuto(s)" />
              自动
            </label>
          </template>
          <template v-else>
            <span class="faint tiny">已是最新</span>
            <label class="auto-toggle" :title="'自动升级'">
              <input type="checkbox" :checked="updates[s.id].auto_upgrade" @change="toggleAuto(s)" />
              自动
            </label>
          </template>
        </div>

        <footer class="svc-actions">
          <a v-if="s.link && s.port && !s.library_only" class="btn btn-sm btn-primary" :href="s.link"
             target="_blank" rel="noopener" :class="{ dim: !s.running }">打开</a>
          <template v-if="session.isAdmin && s.unit_name && !s.library_only">
            <button v-if="s.running" class="btn btn-sm" :disabled="busy === s.id"
                    @click="doAction(s, 'stop')">停止</button>
            <button v-else class="btn btn-sm" :disabled="busy === s.id"
                    @click="doAction(s, 'start')">启动</button>
            <button class="btn btn-sm" :disabled="busy === s.id" @click="doAction(s, 'restart')">重启</button>
          </template>
          <button v-if="session.isAdmin" class="btn btn-danger btn-sm"
                  :disabled="busy === s.id" @click="doUninstall(s)">卸载</button>
        </footer>
      </article>
    </div>
  </div>
</template>

<style scoped>
.list { grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }
.svc { padding: 16px 18px 14px; display: flex; flex-direction: column; gap: 10px; min-width: 0; }

.svc-head { display: flex; align-items: flex-start; gap: 12px; min-width: 0; }
.svc-ident { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.svc-ident h3 {
  font-size: 15px; font-weight: 600; line-height: 1.35;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.svc-desc {
  font-size: 12.5px; color: var(--muted); line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}

.chip {
  display: inline-flex; align-items: center; font-size: 11px; font-weight: 500;
  padding: 3px 9px; border-radius: 999px; white-space: nowrap; flex: none;
  border: 1px solid transparent;
}
.chip-live { background: var(--accent-soft); color: var(--accent); border-color: #cfe6dc; }
.chip-off { background: var(--amber-soft); color: var(--amber); border-color: #efdcb8; }
.chip-lib { background: #ece8dd; color: var(--ink-2); border-color: var(--line-strong); }
.chip-up { background: #e6f2ff; color: #1a5fb4; border-color: #c3dcf7; }

.update-row {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 7px 10px; border-radius: 8px; background: #f7f5ee;
}
.pbar { flex: 1; height: 4px; border-radius: 999px; background: #e8e4d8; overflow: hidden; min-width: 60px; }
.pbar i { display: block; height: 100%; background: var(--accent); transition: width .4s var(--ease); }
.auto-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 11.5px; color: var(--ink-2); cursor: pointer; }

.svc-specs {
  display: flex; gap: 10px; flex-wrap: nowrap; overflow: hidden;
  font-size: 11.5px; color: var(--faint); white-space: nowrap;
}
.svc-specs span { flex: none; }
.svc-specs span:first-child { color: var(--ink-2); font-weight: 500; }

.svc-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: auto; padding-top: 4px; align-items: center; }
.svc-actions .btn { flex: 1 1 auto; justify-content: center; min-width: 72px; }
.btn.dim { opacity: .65; }

/* 卸载是破坏性操作，弱化为文字按钮，避免抢占主操作视线 */
.svc-actions .btn-danger {
  flex: 0 0 auto; min-width: 0;
  background: transparent; border-color: transparent;
  color: var(--red); padding: 6px 10px; margin-left: auto;
}
.svc-actions .btn-danger:hover:not(:disabled) {
  background: var(--red-soft); border-color: transparent;
}

.empty { padding: 44px 20px; text-align: center; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }

@media (max-width: 640px) {
  .list { grid-template-columns: 1fr; }
  .svc { padding: 14px; }
  .svc-head { gap: 10px; }
  .svc-ident h3 { font-size: 14.5px; }
  .svc-specs { flex-wrap: wrap; white-space: normal; gap: 4px 10px; }
  .svc-actions .btn { flex: 1 1 45%; }
}
</style>
