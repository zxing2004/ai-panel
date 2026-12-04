<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { session } from '../session'

const data = ref(null)
const src = ref(null)
const apt = ref(null)
const probing = ref(false)
const aptBusy = ref(false)
const loading = ref(true)
const error = ref('')
const toast = ref('')
const busy = ref('')

const VENDOR_CLASS = {
  nvidia: 'badge-jade', amd: 'badge-jade', intel: 'badge-jade',
  unknown: 'badge-red', aspeed: 'badge-gray', qemu: 'badge-gray', vmware: 'badge-gray',
}

const usable = computed(() => (data.value?.gpus || []).filter(g => g.usable))
const others = computed(() => (data.value?.gpus || []).filter(g => !g.usable))

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 4500)
}

const DOMAIN_LABEL = {
  pypi: 'Python 依赖', torch: 'PyTorch 权重', hf: '模型下载', git: '源码仓库',
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.envGpu()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
  try { src.value = await api.sourcesStatus() } catch { src.value = null }
  try { apt.value = await api.aptStatus() } catch { apt.value = null }

  // 首次访问（无缓存）时自动测一次，避免面板全是"未测速"
  const domains = Object.values(src.value?.domains || {})
  const empty = domains.length > 0 && domains.every(d => !d.measured || !d.measured.length)
  if (empty && !probing.value) {
    probing.value = true
    try {
      await api.sourcesProbeAll()
      src.value = await api.sourcesStatus()
    } catch { /* 静默失败，用户可手动重测 */ }
    finally { probing.value = false }
  }
}

async function applyApt() {
  if (!confirm('切换 Ubuntu 软件源会修改 /etc/apt/sources.list.d/ 并执行 apt-get update。\n系统会自动备份，校验失败会回滚。继续？')) return
  aptBusy.value = true
  try {
    const r = await api.aptApply()
    flash(`已切换到 ${r.base}`)
    apt.value = await api.aptStatus()
  } catch (e) {
    flash('切换失败：' + e.message)
    apt.value = await api.aptStatus().catch(() => null)
  } finally {
    aptBusy.value = false
  }
}

async function probeAll() {
  probing.value = true
  try {
    await api.sourcesProbeAll()
    src.value = await api.sourcesStatus()
    flash('测速完成，已更新各下载域的最优源')
  } catch (e) {
    flash('测速失败：' + e.message)
  } finally {
    probing.value = false
  }
}

async function install(g, part) {
  const label = part === 'driver' ? '驱动' : part === 'runtime' ? '加速运行时' : '驱动与运行时'
  if (!confirm(`确认为 ${g.name} 安装${label}？该操作会修改系统软件包，可能需要重启。`)) return
  busy.value = g.vendor + part
  try {
    const r = await api.envInstall(g.vendor, part)
    flash(`已提交安装任务 ${r.task_id.slice(0, 8)}，进度见任务中心`)
  } catch (e) {
    flash('提交失败：' + e.message)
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
      <p class="muted" v-if="data">
        检测到 {{ data.summary.total }} 个显示设备，
        其中 {{ data.summary.usable }} 个可用于加速
        <span v-if="data.multi_vendor" class="badge badge-amber" style="margin-left:8px">多厂商并存</span>
      </p>
      <p class="muted" v-else>检测中…</p>
      <button class="btn btn-sm" @click="load" :disabled="loading">
        {{ loading ? '检测中…' : '重新检测' }}
      </button>
    </div>

    <!-- 告警 -->
    <div v-if="data?.warnings?.length" class="card warnings">
      <h3>需要注意</h3>
      <ul>
        <li v-for="(w, i) in data.warnings" :key="i">{{ w }}</li>
      </ul>
    </div>

    <!-- 可用加速卡 -->
    <div v-for="g in usable" :key="g.pci" class="card gpu">
      <div class="between head">
        <div class="row">
          <h3>{{ g.name }}</h3>
          <span class="badge" :class="VENDOR_CLASS[g.vendor]">{{ g.vendor_label }}</span>
          <span v-if="g.vram_gb" class="badge badge-gray">{{ g.vram_gb }} GB 显存</span>
        </div>
        <span class="mono faint tiny">{{ g.pci }}</span>
      </div>

      <div class="kv">
        <div>
          <span class="faint">内核驱动</span>
          <b class="mono">{{ g.driver_module || '未加载' }}</b>
          <span class="badge" :class="g.driver_loaded ? 'badge-jade' : 'badge-red'">
            {{ g.driver_loaded ? '已加载' : '未加载' }}
          </span>
        </div>
        <div>
          <span class="faint">{{ g.runtime?.label || '加速运行时' }}</span>
          <b class="mono">{{ g.runtime?.version || '—' }}</b>
          <span class="badge" :class="g.runtime?.installed ? 'badge-jade' : 'badge-amber'">
            {{ g.runtime?.installed ? '已安装' : '未安装' }}
          </span>
        </div>
        <div v-if="g.runtime?.driver">
          <span class="faint">运行时驱动版本</span><b class="mono">{{ g.runtime.driver }}</b>
        </div>
      </div>

      <div v-if="g.notes?.length" class="notes">
        <span v-for="n in g.notes" :key="n" class="note">{{ n }}</span>
      </div>

      <div v-if="session.isAdmin" class="actions">
        <button class="btn btn-sm" :disabled="busy === g.vendor + 'driver'"
                @click="install(g, 'driver')">安装驱动</button>
        <button class="btn btn-sm" :disabled="busy === g.vendor + 'runtime'"
                @click="install(g, 'runtime')">安装加速运行时</button>
        <button class="btn btn-primary btn-sm" :disabled="busy === g.vendor + 'all'"
                @click="install(g, 'all')">一键安装</button>
      </div>
      <p v-else class="faint tiny">只读账号仅可查看，安装需管理员权限。</p>
    </div>

    <!-- 不可用/未识别设备 -->
    <div v-if="others.length" class="card gpu muted-card">
      <h3>其他显示设备（不用于加速）</h3>
      <div v-for="g in others" :key="g.pci" class="other">
        <span class="badge" :class="VENDOR_CLASS[g.vendor] || 'badge-gray'">{{ g.vendor_label }}</span>
        <span>{{ g.name }}</span>
        <span class="mono faint tiny">{{ g.pci }}</span>
        <span v-if="g.vendor === 'unknown'" class="faint tiny">
          无法识别厂商，可执行 <code>lspci -nn</code> 查看设备 ID 后手动确认
        </span>
      </div>
    </div>

    <!-- 下载源 -->
    <div v-if="src" class="card srcpanel">
      <div class="between">
        <div class="row">
          <h3>下载源</h3>
          <span class="badge badge-gray">{{ src.mode === 'auto' ? '自动选优' : '固定源' }}</span>
        </div>
        <button class="btn btn-sm" :disabled="probing" @click="probeAll">
          {{ probing ? '测速中…' : '重新测速' }}
        </button>
      </div>

      <div class="srcdoms">
        <div v-for="(v, k) in src.domains" :key="k" class="srcdom">
          <div class="srcdom-head">
            <span class="srcdom-name">{{ DOMAIN_LABEL[k] || k }}</span>
            <span class="faint tiny" v-if="v.measured && v.measured.length">
              最优 {{ (v.measured.find(m => m.ok) || {}).label || '无' }}
            </span>
            <span class="faint tiny" v-else>未测速</span>
          </div>
          <div class="srcrows">
            <div v-for="m in v.measured" :key="m.id" class="srcrow" :class="{ best: m.ok && m === v.measured.find(x => x.ok) }">
              <span class="srcname">{{ m.label }}</span>
              <span class="mono tiny" v-if="m.ok">{{ m.ttfb_ms }}ms · {{ m.kbps }}KB/s</span>
              <span class="mono tiny bad" v-else>{{ m.error || '不可用' }}</span>
            </div>
            <div v-if="!v.measured || !v.measured.length" class="faint tiny">尚未测速</div>
          </div>
        </div>
      </div>
      <!-- Ubuntu 归档源 -->
      <div v-if="apt" class="aptblock">
        <div class="between">
          <div class="row">
            <span class="srcdom-name">Ubuntu 软件源</span>
            <span class="badge badge-gray">{{ apt.pretty }}</span>
            <span class="faint tiny">当前 {{ apt.current_label }}</span>
          </div>
          <button class="btn btn-sm" :disabled="aptBusy" @click="applyApt">
            {{ aptBusy ? '切换中…' : '切换到最优源' }}
          </button>
        </div>
        <div class="aptrows">
          <div v-for="m in apt.measured" :key="m.id" class="srcrow"
               :class="{ best: apt.best && m.id === apt.best.id }">
            <span class="srcname">{{ m.label }}</span>
            <span class="mono tiny" v-if="m.ok">{{ m.ttfb_ms }}ms · {{ m.kbps }}KB/s</span>
            <span class="mono tiny bad" v-else>{{ m.error || '不可用' }}</span>
          </div>
        </div>

        <p class="faint tiny">
          切换前完整备份，切换后执行 apt-get update 校验，失败自动回滚。
          当前源不比最优慢 {{ apt.switch_ratio }} 倍以上时不自动切换。
        </p>
      </div>

      <p class="faint tiny">
        安装前按 TTFB(40%) + 带宽(60%) 实测选源，结果缓存 {{ Math.round(src.ttl_seconds / 60) }} 分钟；
        失败自动降级到次优源。设 AIPANEL_SOURCE_MODE=fixed 可改为固定源。
      </p>
    </div>

    <p class="faint foot">
      检测依据：PCI 枚举（lspci）+ 厂商工具（nvidia-smi / rocm-smi）+ sysfs 驱动绑定状态。
      任一工具缺失时自动降级，不会影响其它设备的识别。
    </p>
  </div>
</template>

<style scoped>
.warnings { padding: 16px 18px; border-left: 3px solid var(--amber); background: var(--amber-soft); }
.warnings h3 { font-size: 13px; color: var(--amber); margin-bottom: 8px; }
.warnings ul { margin: 0; padding-left: 18px; }
.warnings li { font-size: 12.5px; color: var(--amber); line-height: 1.75; }

.gpu { padding: 18px; display: flex; flex-direction: column; gap: 14px; }
.head h3 { font-size: 15px; }
.kv { display: flex; gap: 30px; flex-wrap: wrap; }
.kv > div { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.kv span.faint { font-size: 11px; }
.kv b { font-size: 13px; font-weight: 500; }

.notes { display: flex; flex-wrap: wrap; gap: 8px; }
.note {
  font-size: 11.5px; padding: 5px 10px; border-radius: 8px;
  background: #f7f5ee; color: var(--ink-2); border-left: 2px solid var(--line-strong);
}
.actions { display: flex; gap: 8px; flex-wrap: wrap; }

.muted-card { opacity: .85; }
.other { display: flex; align-items: center; gap: 10px; padding: 7px 0; font-size: 13px; flex-wrap: wrap; }
.tiny { font-size: 11.5px; }
.foot { font-size: 12px; line-height: 1.7; }

.srcpanel { padding: 16px 18px; display: flex; flex-direction: column; gap: 14px; }
.srcpanel h3 { font-size: 14px; }
.srcdoms { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; }
.srcdom { display: flex; flex-direction: column; gap: 6px; }
.srcdom-head { display: flex; align-items: baseline; gap: 8px; }
.srcdom-name { font-size: 12.5px; font-weight: 600; }
.srcrows { display: flex; flex-direction: column; gap: 3px; }
.srcrow {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  font-size: 11.5px; padding: 4px 8px; border-radius: 6px; background: #f7f5ee;
}
.srcrow.best { background: var(--accent-soft); }
.srcrow.best .srcname { color: var(--accent); font-weight: 600; }
.srcname { color: var(--ink-2); }
.aptblock { border-top: 1px dashed var(--line); padding-top: 12px; display: flex; flex-direction: column; gap: 8px; }
.aptrows { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 4px; }
.mono.bad { color: var(--red); }
.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }
</style>
