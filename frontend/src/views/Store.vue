<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import { session } from '../session'
import ServiceLogo from '../components/ServiceLogo.vue'

const items = ref([])
const categories = ref([])
const loading = ref(true)
const error = ref('')
const toast = ref('')
const busy = ref('')
const runnability = ref(null)
const activeTasks = ref({})      // service_id -> {progress, message, id}
let pollTimer = null

const filter = ref('')
const verdictFilter = ref('')
const dialog = ref(null)
const method = ref('native')
const confirmScript = ref(false)

const CAT_LABEL = {
  llm: '语言', agent: 'Agent', image: '图像', video: '视频',
  music: '音乐', speech: '语音', search: '检索', ui: '界面', infra: '基础设施',
}

const VERDICTS = [
  { key: '', label: '全部' },
  { key: 'recommended', label: '推荐' },
  { key: 'feasible', label: '可运行' },
  { key: 'blocked', label: '不可行' },
  { key: 'installed', label: '已安装' },
]

const filtered = computed(() => items.value.filter(i => {
  if (filter.value && i.category !== filter.value) return false
  if (verdictFilter.value && (i.runnability?.verdict || '') !== verdictFilter.value) return false
  return true
}))

const counts = computed(() => runnability.value?.summary || {})

const catLabel = (c) => CAT_LABEL[c] || c
const verdictClass = (v) => ({
  recommended: 'badge-jade', feasible: 'badge-amber',
  blocked: 'badge-red', installed: 'badge-dark',
}[v] || 'badge-gray')

/** ISO 时间压缩为 "20:38 更新"，避免概览卡片副标题冗长 */
const shortTime = (iso) => {
  const m = String(iso || '').match(/T(\d{2}:\d{2})/)
  return m ? `${m[1]} 更新` : ''
}

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 3600)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const d = await api.store()
    items.value = d.items
    categories.value = d.categories
    runnability.value = d.runnability || null
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
  await loadTasks()
}

/** 拉取进行中的安装/卸载任务，用于在卡片上直接反馈进度 */
async function loadTasks() {
  try {
    const d = await api.tasks(50)
    const map = {}
    for (const t of (d.items || [])) {
      if (t.status === 'running' || t.status === 'pending') {
        map[t.service_id] = { id: t.id, progress: t.progress || 0, action: t.action, message: t.message }
      }
    }
    activeTasks.value = map
    schedulePoll(Object.keys(map).length > 0)
  } catch { /* 无任务接口权限时静默 */ }
}

/** 有任务时才轮询，结束后自动停止 */
function schedulePoll(active) {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null }
  if (!active) return
  pollTimer = setTimeout(async () => {
    await loadTasks()
    // 任务结束后刷新卡片列表，让「已安装」状态及时出现
    if (Object.keys(activeTasks.value).length === 0) await load()
  }, 2500)
}

function openInstall(svc) {
  dialog.value = svc
  method.value = 'native'
  confirmScript.value = false
}

async function doInstall() {
  if (!dialog.value) return
  const svc = dialog.value
  busy.value = svc.id
  try {
    const r = await api.install(svc.id, method.value, confirmScript.value)
    dialog.value = null
    activeTasks.value = { ...activeTasks.value, [svc.id]: { id: r.task_id, progress: 1, action: 'install', message: '已提交' } }
    schedulePoll(true)
    flash(`已开始安装 ${svc.name}，可在卡片上查看进度`)
    await load()
  } catch (e) {
    flash('安装失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

const isScriptType = computed(() => dialog.value?.install?.native?.type === 'script')

onMounted(load)
onBeforeUnmount(() => { if (pollTimer) clearTimeout(pollTimer) })
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="card toast">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <!-- 运行可行性概览 -->
    <div v-if="runnability && !runnability.error" class="card runpanel">
      <div class="between">
        <h3>运行可行性</h3>
        <span class="faint tiny">{{ shortTime(runnability.generated_at) }}</span>
      </div>
      <div class="rungrid">
        <div class="runcell">
          <span class="runcell-k">可用显存</span>
          <b>{{ runnability.vram?.headroom_gb }}<em>GB</em></b>
          <span class="runcell-s">共 {{ runnability.vram?.total_gb }}GB · 已用 {{ runnability.vram?.used_gb }}GB</span>
        </div>
        <div class="runcell">
          <span class="runcell-k">常驻基线</span>
          <b>{{ runnability.baseline?.vram_gb }}<em>GB</em></b>
          <span class="runcell-s">{{ (runnability.baseline?.resident_running || []).join('、') || '无常驻服务' }}</span>
        </div>
        <div class="runcell runcell-count">
          <span class="runcell-k">可装情况</span>
          <div class="counting">
            <span class="pill pill-jade">推荐 {{ counts.recommended || 0 }}</span>
            <span class="pill pill-amber">可运行 {{ counts.feasible || 0 }}</span>
            <span class="pill pill-red">不可行 {{ counts.blocked || 0 }}</span>
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="runnability?.error" class="card warn-small">
      运行可行性数据暂不可用：{{ runnability.error }}
    </div>

    <!-- 筛选 -->
    <div class="filters">
      <div class="tabs">
        <button class="tab" :class="{ on: filter === '' }" @click="filter = ''">全部</button>
        <button v-for="c in categories" :key="c" class="tab"
                :class="{ on: filter === c }" @click="filter = c">{{ catLabel(c) }}</button>
      </div>
      <div class="tabs">
        <button v-for="v in VERDICTS" :key="v.key" class="tab"
                :class="{ on: verdictFilter === v.key }" @click="verdictFilter = v.key">
          {{ v.label }}
        </button>
      </div>
    </div>

    <div class="grid list">
      <article v-for="s in filtered" :key="s.id" class="card svc">
        <!-- 头部：图标 / 标题+简述 / 状态 -->
        <header class="svc-head">
          <ServiceLogo :id="s.id" :name="s.name" :size="40" />
          <div class="svc-ident">
            <h3 :title="s.name">{{ s.name }}</h3>
            <p class="svc-desc" :title="s.description">{{ s.description }}</p>
          </div>
          <span v-if="s.installed" class="chip chip-on">已安装</span>
        </header>

        <!-- 关键规格：单行，窄屏换行 -->
        <p class="svc-specs">
          <span>{{ catLabel(s.category) }}</span>
          <span v-if="s.port" class="mono">:{{ s.port }}</span>
          <span>显存 {{ s.resources.vram_peak_gb }}G</span>
          <span>磁盘 {{ s.resources.disk_gb }}G</span>
        </p>

        <!-- 可行性：一个主结论 + 一个补充 -->
        <p v-if="s.runnability?.verdict" class="svc-run">
          <span class="chip" :class="verdictClass(s.runnability.verdict)">
            {{ s.runnability.verdict_label }} · {{ s.runnability.contextual_level }}
          </span>
          <span v-if="s.runnability.requires_release" class="svc-hint">
            需错峰让出 {{ s.runnability.release_gb }}G
          </span>
          <span v-else class="svc-hint faint">瓶颈 {{ s.runnability.binding_resource }}</span>
        </p>

        <p v-if="s.perf" class="svc-perf">{{ s.perf.benchmark }} → {{ s.perf.measured }}</p>

        <div v-if="activeTasks[s.id]" class="svc-progress">
          <div class="pbar"><i :style="{ width: (activeTasks[s.id].progress || 1) + '%' }"></i></div>
          <span class="faint tiny">
            安装中 {{ activeTasks[s.id].progress || 0 }}%
            · <router-link to="/tasks">查看日志</router-link>
          </span>
        </div>

        <footer class="svc-actions">
          <template v-if="s.installed">
            <a v-if="s.link" class="btn btn-sm btn-primary" :href="s.link" target="_blank" rel="noopener">打开</a>
            <router-link class="btn btn-sm" to="/services">我的服务</router-link>
          </template>
          <template v-else>
            <button v-if="session.isAdmin" class="btn btn-primary btn-sm"
                    :disabled="busy === s.id || !!activeTasks[s.id]"
                    @click="openInstall(s)">
              {{ activeTasks[s.id] ? '安装中…' : '安装' }}
            </button>
            <span v-else class="svc-hint faint">仅管理员可安装</span>
          </template>
        </footer>
      </article>
    </div>

    <p v-if="!filtered.length && !loading" class="card empty">当前筛选下没有服务</p>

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
              <div><strong>原生安装</strong><small>独立虚拟环境，与 systemd 集成</small></div>
            </label>
            <label class="method" :class="{ on: method === 'docker', disabled: !dialog.install?.docker }">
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
          <label class="check"><input type="checkbox" v-model="confirmScript" /> 我已知晓并同意执行</label>
        </div>

        <div class="specs">
          <div><span class="faint">显存峰值</span><b>{{ dialog.resources.vram_peak_gb }} G</b></div>
          <div><span class="faint">内存</span><b>{{ dialog.resources.ram_gb }} G</b></div>
          <div><span class="faint">磁盘</span><b>{{ dialog.resources.disk_gb }} G</b></div>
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
/* —— 可行性概览 —— */
.runpanel { padding: 16px 18px; display: flex; flex-direction: column; gap: 14px; }
.runpanel h3 { font-size: 14px; }
.rungrid { display: flex; gap: 32px; flex-wrap: wrap; align-items: flex-start; }
.runcell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.runcell-k { font-size: 11.5px; color: var(--muted); }
.runcell b { font-size: 22px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.2; }
.runcell b em { font-size: 11px; font-style: normal; font-weight: 400; color: var(--faint); margin-left: 3px; }
.runcell-s { font-size: 11px; color: var(--faint); }
.runcell-count { margin-left: auto; }
.counting { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.pill {
  font-size: 11px; padding: 3px 9px; border-radius: 999px; font-weight: 500;
  border: 1px solid transparent; white-space: nowrap;
}
.pill-jade { background: var(--accent-soft); color: var(--accent); border-color: #cfe6dc; }
.pill-amber { background: var(--amber-soft); color: var(--amber); border-color: #efdcb8; }
.pill-red { background: var(--red-soft); color: var(--red); border-color: #eed3cd; }

/* —— 筛选 —— */
.filters { display: flex; flex-direction: column; gap: 8px; }
.tabs { display: flex; gap: 4px; flex-wrap: wrap; }
.tab {
  padding: 6px 12px; border-radius: 999px; border: 1px solid transparent;
  background: transparent; color: var(--muted); font-size: 12.5px;
  cursor: pointer; transition: all .16s var(--ease); font-family: inherit;
  white-space: nowrap;
}
.tab:hover { background: #ece8dd; color: var(--ink); }
.tab.on { background: var(--dark); color: var(--jade); }

/* —— 卡片 —— */
.list { grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }
.svc {
  padding: 16px 18px 14px;
  display: flex; flex-direction: column; gap: 10px;
  min-width: 0;
}

/* 头部：图标固定，文字区可压缩，状态徽标不换行 */
.svc-head { display: flex; align-items: flex-start; gap: 12px; min-width: 0; }
.svc-ident { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.svc-ident h3 {
  font-size: 15px; font-weight: 600; line-height: 1.35;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}
.svc-desc {
  font-size: 12.5px; color: var(--muted); line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}

.chip {
  display: inline-flex; align-items: center;
  font-size: 11px; font-weight: 500; line-height: 1.4;
  padding: 3px 9px; border-radius: 999px;
  white-space: nowrap; flex: none;
  border: 1px solid transparent;
}
.chip-on { background: var(--dark); color: var(--jade); }

/* 规格行：桌面单行省略，窄屏自动换行 */
.svc-specs {
  display: flex; gap: 10px; flex-wrap: nowrap; overflow: hidden;
  font-size: 11.5px; color: var(--faint); white-space: nowrap;
}
.svc-specs span { flex: none; }
.svc-specs span:first-child { color: var(--ink-2); font-weight: 500; }

.svc-run { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.svc-hint { font-size: 11.5px; color: var(--ink-2); }
.svc-perf { font-size: 11.5px; color: var(--accent); }

.svc-progress { display: flex; flex-direction: column; gap: 5px; }
.pbar { height: 4px; border-radius: 999px; background: #e8e4d8; overflow: hidden; }
.pbar i { display: block; height: 100%; background: var(--accent); transition: width .4s var(--ease); }

.svc-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: auto; padding-top: 4px; }
.svc-actions .btn { flex: 1; justify-content: center; min-width: 96px; }

.empty { padding: 44px 20px; text-align: center; color: var(--muted); font-size: 13px; }
.warn-small { padding: 12px 16px; font-size: 12.5px; color: var(--amber); background: var(--amber-soft); }
.tiny { font-size: 11.5px; }

.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }

/* —— 弹窗 —— */
.mask { position: fixed; inset: 0; background: rgba(9,12,10,.45); display: grid; place-items: center; padding: 20px; z-index: 50; }
.modal { width: min(520px, 100%); padding: 22px; display: flex; flex-direction: column; gap: 16px; box-shadow: var(--shadow-lg); }
.methods { display: flex; flex-direction: column; gap: 8px; }
.method { display: flex; gap: 10px; align-items: flex-start; padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); cursor: pointer; transition: all .16s var(--ease); }
.method.on { border-color: var(--jade-2); background: var(--accent-soft); }
.method.disabled { opacity: .5; cursor: not-allowed; }
.method input { margin-top: 2px; accent-color: var(--accent); }
.method strong { display: block; font-size: 13px; margin-bottom: 2px; }
.method small { font-size: 11.5px; color: var(--muted); word-break: break-all; }
.warn { background: var(--amber-soft); color: var(--amber); padding: 12px; border-radius: var(--radius-sm); font-size: 12.5px; line-height: 1.6; }
.check { display: flex; align-items: center; gap: 6px; margin-top: 8px; color: var(--ink-2); }
.specs { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.specs div { display: flex; flex-direction: column; gap: 2px; }
.specs span { font-size: 11px; }
.specs b { font-size: 14px; font-weight: 600; }
.foot { display: flex; justify-content: flex-end; gap: 8px; }

/* —— 响应式 —— */
@media (max-width: 640px) {
  .rungrid { gap: 18px; }
  .runcell-count { margin-left: 0; width: 100%; }
  .list { grid-template-columns: 1fr; }
  .svc { padding: 14px; }
  .svc-head { gap: 10px; }
  .svc-ident h3 { font-size: 14.5px; }
  .svc-specs { flex-wrap: wrap; white-space: normal; gap: 4px 10px; }
  .svc-actions .btn { flex: 1 1 45%; }
  .specs { grid-template-columns: 1fr 1fr; }
}
</style>
