<script setup>
const ACTION_LABEL = { install: '安装', uninstall: '卸载', upgrade: '升级' }
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'

const tasks = ref([])
const selected = ref(null)
const log = ref('')
const offset = ref(0)
const error = ref('')
let timer = null

const statusClass = (s) => ({
  success: 'badge-jade', running: 'badge-amber',
  failed: 'badge-red', pending: 'badge-gray',
}[s] || 'badge-gray')

const statusLabel = (s) => ({
  success: '成功', running: '执行中', failed: '失败', pending: '排队',
}[s] || s)

const activeCount = computed(() =>
  tasks.value.filter(t => t.status === 'running' || t.status === 'pending').length)

async function loadTasks() {
  try {
    const d = await api.tasks(30)
    tasks.value = d.items
  } catch (e) {
    error.value = e.message
  }
}

async function openTask(t) {
  selected.value = t
  log.value = ''
  offset.value = 0
  await pullLog()
}

async function pullLog() {
  if (!selected.value) return
  try {
    const r = await api.taskLog(selected.value.id, offset.value)
    if (r.content) {
      log.value += r.content
      offset.value = r.offset
    }
  } catch { /* 忽略轮询失败 */ }
}

async function refreshSelected() {
  if (!selected.value) return
  try {
    const t = await api.task(selected.value.id)
    selected.value = t
    const idx = tasks.value.findIndex(x => x.id === t.id)
    if (idx >= 0) tasks.value[idx] = t
  } catch { /* ignore */ }
}

function startPolling() {
  stopPolling()
  timer = setInterval(async () => {
    await loadTasks()
    if (selected.value) {
      await pullLog()
      await refreshSelected()
    }
  }, 2000)
}

function stopPolling() {
  if (timer) { clearInterval(timer); timer = null }
}

onMounted(async () => {
  await loadTasks()
  startPolling()
})
onBeforeUnmount(stopPolling)

watch(selected, () => { /* 切换时重开滚动 */ })
</script>

<template>
  <div class="stack">
    <div v-if="error" class="card err">{{ error }}</div>

    <div class="between">
      <p class="muted">
        共 {{ tasks.length }} 条任务
        <span v-if="activeCount" class="badge badge-amber" style="margin-left:8px">
          {{ activeCount }} 个进行中
        </span>
      </p>
      <button class="btn btn-sm" @click="loadTasks">刷新</button>
    </div>

    <div class="layout">
      <div class="card list">
        <table>
          <thead>
            <tr><th>动作</th><th>服务</th><th>方式</th><th>状态</th><th>开始</th></tr>
          </thead>
          <tbody>
            <tr v-for="t in tasks" :key="t.id" class="row-task"
                :class="{ on: selected && selected.id === t.id }" @click="openTask(t)">
              <td>{{ ACTION_LABEL[t.action] || t.action }}</td>
              <td>{{ t.service_id }}</td>
              <td class="faint">{{ t.method }}</td>
              <td><span class="badge" :class="statusClass(t.status)">{{ statusLabel(t.status) }}</span></td>
              <td class="faint mono tiny">{{ (t.created_at || '').slice(11, 19) }}</td>
            </tr>
            <tr v-if="!tasks.length"><td colspan="5" class="faint center">暂无任务</td></tr>
          </tbody>
        </table>
      </div>

      <div class="card detail">
        <div v-if="!selected" class="faint center pad">选择左侧任务查看日志</div>
        <template v-else>
          <div class="between head">
            <div>
              <h3>{{ ACTION_LABEL[selected.action] || selected.action }} · {{ selected.service_id }}</h3>
              <p class="faint tiny">{{ selected.message }}</p>
            </div>
            <span class="badge" :class="statusClass(selected.status)">{{ statusLabel(selected.status) }}</span>
          </div>
          <pre class="log">{{ log || '暂无输出' }}</pre>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; align-items: start; }
.list { overflow: hidden; }
.row-task { cursor: pointer; transition: background .14s var(--ease); }
.row-task:hover { background: #faf9f5; }
.row-task.on { background: var(--accent-soft); }
.tiny { font-size: 11.5px; }
.center { text-align: center; }
.pad { padding: 40px 0; }

.detail { display: flex; flex-direction: column; min-height: 380px; overflow: hidden; }
.head { padding: 16px 18px; border-bottom: 1px solid var(--line); }
.log {
  margin: 0; padding: 16px 18px; flex: 1;
  font-family: var(--font-mono); font-size: 12px; line-height: 1.75;
  background: var(--dark-2); color: #cfd8d2;
  overflow: auto; max-height: 62vh; white-space: pre-wrap; word-break: break-all;
}
.err { padding: 16px; color: var(--red); background: var(--red-soft); }

@media (max-width: 980px) { .layout { grid-template-columns: 1fr; } }
</style>
