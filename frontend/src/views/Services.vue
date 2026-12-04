<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'

const items = ref([])
const loading = ref(true)
const error = ref('')
const toast = ref('')
const busy = ref('')

const filter = ref('all')
const dialog = ref(null)   // 当前打开的服务
const method = ref('native')
const confirmScript = ref(false)

const CATEGORIES = [
  { key: 'all', label: '全部' },
  { key: 'llm', label: '语言' },
  { key: 'agent', label: 'Agent' },
  { key: 'image', label: '图像' },
  { key: 'video', label: '视频' },
  { key: 'music', label: '音乐' },
  { key: 'speech', label: '语音' },
  { key: 'ui', label: '界面' },
]

const CAT_LABEL = Object.fromEntries(CATEGORIES.map(c => [c.key, c.label]))

const filtered = computed(() =>
  filter.value === 'all' ? items.value : items.value.filter(i => i.category === filter.value))

const installedCount = computed(() => items.value.filter(i => i.installed).length)

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 3600)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const d = await api.services()
    items.value = d.items
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function openInstall(svc) {
  dialog.value = svc
  method.value = svc.install?.docker ? 'native' : 'native'
  confirmScript.value = false
}

async function doInstall() {
  if (!dialog.value) return
  const svc = dialog.value
  busy.value = svc.id
  try {
    const r = await api.install(svc.id, method.value, confirmScript.value)
    dialog.value = null
    flash(`已提交安装任务 ${r.task_id.slice(0, 8)}，可在任务中心查看进度`)
    await load()
  } catch (e) {
    flash('安装失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

async function doUninstall(svc) {
  if (!confirm(`确认卸载「${svc.name}」？将移除其虚拟环境、应用目录与 systemd 单元。`)) return
  busy.value = svc.id
  try {
    await api.uninstall(svc.id)
    flash(`已提交卸载任务：${svc.name}`)
    await load()
  } catch (e) {
    flash('卸载失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

async function doAction(svc, action) {
  busy.value = svc.id
  try {
    await api.action(svc.id, action)
    flash(`${svc.name} 已${action === 'start' ? '启动' : action === 'stop' ? '停止' : '重启'}`)
    await load()
  } catch (e) {
    flash('操作失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

const isScriptType = computed(() => dialog.value?.install?.native?.type === 'script')

onMounted(load)
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="toast card">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <div class="between">
      <div class="tabs">
        <button v-for="c in CATEGORIES" :key="c.key"
                class="tab" :class="{ on: filter === c.key }"
                @click="filter = c.key">{{ c.label }}</button>
      </div>
      <p class="muted">已安装 {{ installedCount }} / {{ items.length }}</p>
    </div>

    <div class="grid list">
      <div v-for="s in filtered" :key="s.id" class="card svc">
        <div class="between head">
          <div class="row">
            <h3>{{ s.name }}</h3>
            <span v-if="s.installed" class="badge badge-dark">已安装</span>
            <span v-else-if="s.running" class="badge badge-jade">运行中</span>
          </div>
          <span class="badge badge-gray">{{ CAT_LABEL[s.category] || s.category }}</span>
        </div>

        <p class="desc">{{ s.description }}</p>

        <div class="meta">
          <span v-if="s.port" class="mono">:{{ s.port }}</span>
          <span class="faint">{{ s.class === 'resident' ? '常驻型' : '按需型' }}</span>
          <span class="faint">显存 {{ s.resources.vram_peak_gb }} G</span>
          <span class="faint">磁盘 {{ s.resources.disk_gb }} G</span>
        </div>

        <p v-if="s.notes" class="faint note">{{ s.notes }}</p>

        <div class="actions">
          <template v-if="!s.installed">
            <button class="btn btn-primary btn-sm" :disabled="busy === s.id" @click="openInstall(s)">
              安装
            </button>
          </template>
          <template v-else>
            <a v-if="s.link && s.port" class="btn btn-sm" :href="s.link" target="_blank" rel="noopener">
              打开页面
            </a>
            <template v-if="s.unit_name">
              <button class="btn btn-sm" :disabled="busy === s.id" @click="doAction(s, 'start')">启动</button>
              <button class="btn btn-sm" :disabled="busy === s.id" @click="doAction(s, 'stop')">停止</button>
              <button class="btn btn-sm" :disabled="busy === s.id" @click="doAction(s, 'restart')">重启</button>
            </template>
            <button class="btn btn-danger btn-sm" :disabled="busy === s.id" @click="doUninstall(s)">卸载</button>
          </template>
        </div>
      </div>
    </div>

    <!-- 安装弹窗 -->
    <div v-if="dialog" class="mask" @click.self="dialog = null">
      <div class="modal card">
        <div class="between">
          <h3>安装 {{ dialog.name }}</h3>
          <button class="btn btn-sm" @click="dialog = null">关闭</button>
        </div>

        <div class="field">
          <label>安装方式</label>
          <div class="methods">
            <label class="method" :class="{ on: method === 'native' }">
              <input type="radio" value="native" v-model="method" />
              <div>
                <strong>原生安装</strong>
                <small>独立虚拟环境，与 systemd 集成，可控性最好</small>
              </div>
            </label>
            <label class="method" :class="{ on: method === 'docker', disabled: !dialog.install?.docker }"
                   :title="dialog.install?.docker ? '' : '该服务未提供 Docker 镜像'">
              <input type="radio" value="docker" v-model="method" :disabled="!dialog.install?.docker" />
              <div>
                <strong>Docker 安装</strong>
                <small>{{ dialog.install?.docker ? dialog.install.docker.image : '无可用镜像' }}</small>
              </div>
            </label>
          </div>
        </div>

        <div v-if="method === 'native' && isScriptType" class="warn">
          <strong>注意</strong>：该方式会执行远程安装脚本，请确认来源可信。
          <label class="check">
            <input type="checkbox" v-model="confirmScript" /> 我已知晓并同意执行
          </label>
        </div>

        <div class="specs">
          <div><span class="faint">显存峰值</span><b>{{ dialog.resources.vram_peak_gb }} GB</b></div>
          <div><span class="faint">内存</span><b>{{ dialog.resources.ram_gb }} GB</b></div>
          <div><span class="faint">磁盘</span><b>{{ dialog.resources.disk_gb }} GB</b></div>
          <div><span class="faint">端口</span><b>{{ dialog.port || '—' }}</b></div>
        </div>

        <div class="foot">
          <button class="btn" @click="dialog = null">取消</button>
          <button class="btn btn-primary" :disabled="busy === dialog.id ||
            (method === 'native' && isScriptType && !confirmScript)" @click="doInstall">
            {{ busy === dialog.id ? '提交中…' : '开始安装' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tabs { display: flex; gap: 4px; flex-wrap: wrap; }
.tab {
  padding: 7px 13px; border-radius: 999px; border: 1px solid transparent;
  background: transparent; color: var(--muted); font-size: 13px;
  cursor: pointer; transition: all .16s var(--ease); font-family: inherit;
}
.tab:hover { background: #ece8dd; color: var(--ink); }
.tab.on { background: var(--dark); color: var(--jade); }

.list { grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }
.svc { padding: 18px; display: flex; flex-direction: column; gap: 10px; }
.head h3 { font-size: 15px; }
.desc { font-size: 13px; color: var(--ink-2); line-height: 1.6; }
.meta { display: flex; gap: 12px; flex-wrap: wrap; font-size: 11.5px; }
.note {
  font-size: 11.5px; line-height: 1.55; padding: 8px 10px;
  background: #f7f5ee; border-radius: 8px; border-left: 2px solid var(--jade-line);
}
.actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: auto; padding-top: 6px; }

.toast {
  padding: 12px 16px; font-size: 13px;
  border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2);
}
.err { padding: 16px; color: var(--red); background: var(--red-soft); }

.mask {
  position: fixed; inset: 0; background: rgba(9, 12, 10, .45);
  display: grid; place-items: center; padding: 20px; z-index: 50;
}
.modal {
  width: min(520px, 100%); padding: 22px;
  display: flex; flex-direction: column; gap: 16px;
  box-shadow: var(--shadow-lg);
}
.methods { display: flex; flex-direction: column; gap: 8px; }
.method {
  display: flex; gap: 10px; align-items: flex-start;
  padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-sm);
  cursor: pointer; transition: all .16s var(--ease);
}
.method.on { border-color: var(--jade-2); background: var(--accent-soft); }
.method.disabled { opacity: .5; cursor: not-allowed; }
.method input { margin-top: 2px; accent-color: var(--accent); }
.method strong { display: block; font-size: 13px; margin-bottom: 2px; }
.method small { font-size: 11.5px; color: var(--muted); word-break: break-all; }

.warn {
  background: var(--amber-soft); color: var(--amber);
  padding: 12px; border-radius: var(--radius-sm); font-size: 12.5px; line-height: 1.6;
}
.check { display: flex; align-items: center; gap: 6px; margin-top: 8px; color: var(--ink-2); }

.specs { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.specs div { display: flex; flex-direction: column; gap: 2px; }
.specs span { font-size: 11px; }
.specs b { font-size: 14px; font-weight: 600; }

.foot { display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 560px) { .specs { grid-template-columns: 1fr 1fr; } }
</style>
