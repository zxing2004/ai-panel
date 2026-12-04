<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'

const status = ref(null)
const results = ref([])
const selected = ref([])
const loading = ref(true)
const testing = ref(false)
const applying = ref(false)
const toast = ref('')
const error = ref('')

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 4000)
}

async function load() {
  loading.value = true
  try {
    status.value = await api.dockerStatus()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function testMirrors() {
  testing.value = true
  error.value = ''
  try {
    const d = await api.mirrorTest()
    results.value = d.items
    selected.value = d.recommended.slice()
    flash(`测速完成，${d.items.filter(i => i.ok).length} 个可用`)
  } catch (e) {
    error.value = e.message
  } finally {
    testing.value = false
  }
}

function toggle(url) {
  const i = selected.value.indexOf(url)
  if (i >= 0) selected.value.splice(i, 1)
  else selected.value.push(url)
}

async function applyMirrors() {
  if (!selected.value.length) { flash('请先选择至少一个加速器'); return }
  applying.value = true
  try {
    const r = await api.mirrorApply(selected.value)
    flash(r.restarted ? '已写入配置并重启 docker，加速器生效' : '配置已写入，但 docker 未重启成功')
    await load()
  } catch (e) {
    flash('应用失败：' + e.message)
  } finally {
    applying.value = false
  }
}

async function installDocker() {
  try {
    const r = await api.dockerInstall()
    flash(`已提交安装任务 ${r.task_id.slice(0, 8)}，请在任务中心查看进度`)
  } catch (e) {
    flash('提交失败：' + e.message)
  }
}

const okCount = computed(() => results.value.filter(r => r.ok).length)

onMounted(async () => { await load(); await testMirrors() })
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="card toast">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <!-- 状态 -->
    <div class="card panel">
      <div class="between">
        <div class="row">
          <span class="dot" :class="status?.running ? 'ok' : 'off'"></span>
          <h3>Docker 环境</h3>
          <span v-if="status" class="badge" :class="status.installed ? (status.running ? 'badge-jade' : 'badge-amber') : 'badge-red'">
            {{ status.installed ? (status.running ? '运行中' : '已安装未运行') : '未安装' }}
          </span>
        </div>
        <button v-if="!status?.installed" class="btn btn-primary btn-sm" @click="installDocker">
          安装 Docker
        </button>
      </div>
      <div class="kv" v-if="status">
        <div><span class="faint">版本</span><b class="mono">{{ status.version || '—' }}</b></div>
        <div><span class="faint">已配置加速器</span><b>{{ status.mirrors.length }} 个</b></div>
        <div><span class="faint">数据目录</span><b class="mono">{{ status.data_root || '默认' }}</b></div>
      </div>
      <p v-if="status?.mirrors?.length" class="current mono">
        当前：{{ status.mirrors.join('  ') }}
      </p>
    </div>

    <!-- 加速器 -->
    <div class="card panel">
      <div class="between">
        <div>
          <h3>镜像加速器</h3>
          <p class="faint tiny">本机直连 Docker Hub 会超时，因此加速器是 Docker 方式的前置依赖。</p>
        </div>
        <div class="row">
          <button class="btn btn-sm" @click="testMirrors" :disabled="testing">
            {{ testing ? '测速中…' : '重新测速' }}
          </button>
          <button class="btn btn-primary btn-sm" @click="applyMirrors"
                  :disabled="applying || !selected.length">
            {{ applying ? '应用中…' : `应用所选 (${selected.length})` }}
          </button>
        </div>
      </div>

      <table v-if="results.length" class="mt">
        <thead>
          <tr><th style="width:52px">选用</th><th>加速器地址</th><th>状态</th><th>延迟</th></tr>
        </thead>
        <tbody>
          <tr v-for="r in results" :key="r.url" :class="{ off: !r.ok }">
            <td>
              <input type="checkbox" :checked="selected.includes(r.url)" :disabled="!r.ok"
                     @change="toggle(r.url)" />
            </td>
            <td class="mono">{{ r.url }}</td>
            <td>
              <span class="badge" :class="r.ok ? 'badge-jade' : 'badge-red'">
                {{ r.ok ? '可用' : '不可用' }}
              </span>
            </td>
            <td class="mono faint">{{ r.ok ? r.ms + ' ms' : (r.status ? 'HTTP ' + r.status : '超时') }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="faint mt">测速中…</p>

      <p class="faint tiny mt">
        写入 <code>/etc/docker/daemon.json</code> 并重启 docker。已存在的其它配置项会保留。
      </p>
    </div>
  </div>
</template>

<style scoped>
.panel { padding: 20px; display: flex; flex-direction: column; gap: 14px; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.dot.ok { background: var(--jade-2); box-shadow: 0 0 0 4px var(--jade-soft); }
.dot.off { background: var(--faint); }

.kv { display: flex; gap: 34px; flex-wrap: wrap; }
.kv div { display: flex; flex-direction: column; gap: 2px; }
.kv span { font-size: 11px; }
.kv b { font-size: 13px; font-weight: 500; }

.current {
  font-size: 12px; color: var(--accent);
  background: var(--accent-soft); padding: 8px 12px; border-radius: 8px;
}
.tiny { font-size: 11.5px; }
.mt { margin-top: 4px; }
tr.off { opacity: .55; }
input[type="checkbox"] { accent-color: var(--accent); width: 15px; height: 15px; }

.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }
</style>
