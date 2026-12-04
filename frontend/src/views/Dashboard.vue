<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import ServiceLogo from '../components/ServiceLogo.vue'

const loading = ref(true)
const error = ref('')
const data = ref(null)

const levelClass = (lv) => ({
  L0: 'badge-jade', L1: 'badge-jade', L2: 'badge-gray', L3: 'badge-amber', L4: 'badge-red',
}[lv] || 'badge-gray')

const verdictClass = (v) => ({
  installed: 'badge-dark', recommended: 'badge-jade',
  feasible: 'badge-amber', blocked: 'badge-red',
}[v] || 'badge-gray')

const vram = computed(() => data.value?.resources.vram || {})
const ram = computed(() => data.value?.resources.ram || {})
const disk = computed(() => data.value?.resources.disk || {})
const cpu = computed(() => data.value?.resources.cpu || {})

const vramPct = computed(() => {
  const t = vram.value.total_gb || 0
  return t ? Math.min(100, Math.round((vram.value.used_gb / t) * 100)) : 0
})
const ramPct = computed(() => {
  const t = ram.value.total_gb || 0
  return t ? Math.min(100, Math.round(((t - ram.value.available_gb) / t) * 100)) : 0
})
const diskPct = computed(() => disk.value.used_pct || 0)

const shown = computed(() => data.value?.assessments || [])

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.assessment()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="stack">
    <div v-if="error" class="card err">{{ error }}</div>

    <div class="between">
      <p class="muted" v-if="data">
        {{ data.host.hostname }} · {{ data.host.os }} · 已运行 {{ Math.round(data.host.uptime_hours) }} 小时
      </p>
      <p class="muted" v-else>加载中…</p>
      <button class="btn btn-sm" @click="load" :disabled="loading">
        {{ loading ? '刷新中…' : '刷新' }}
      </button>
    </div>

    <template v-if="data">
      <!-- 资源卡片 -->
      <div class="grid stats">
        <div class="card stat">
          <div class="between">
            <span class="label">显存</span>
            <span class="badge badge-dark">{{ vram.gpu || '无 GPU' }}</span>
          </div>
          <div class="big">
            <strong>{{ vram.used_gb }}</strong><span>/ {{ vram.total_gb }} GB</span>
          </div>
          <div class="bar"><i :style="{ width: vramPct + '%' }"></i></div>
          <p class="faint sub">可用余量 {{ vram.headroom_gb }} GB</p>
        </div>

        <div class="card stat">
          <div class="between"><span class="label">内存</span><span class="faint mono">{{ ramPct }}%</span></div>
          <div class="big">
            <strong>{{ (ram.total_gb - ram.available_gb).toFixed(1) }}</strong>
            <span>/ {{ ram.total_gb }} GB</span>
          </div>
          <div class="bar"><i :style="{ width: ramPct + '%' }"></i></div>
          <p class="faint sub">可用 {{ ram.available_gb }} GB · swap {{ ram.swap_used_gb }} GB</p>
        </div>

        <div class="card stat">
          <div class="between"><span class="label">磁盘</span><span class="faint mono">{{ diskPct }}%</span></div>
          <div class="big"><strong>{{ disk.free_gb }}</strong><span>GB 可用</span></div>
          <div class="bar"><i :style="{ width: diskPct + '%' }"></i></div>
          <p class="faint sub">总量 {{ disk.total_gb }} GB · 安全余量 {{ disk.headroom_gb }} GB</p>
        </div>

        <div class="card stat">
          <div class="between"><span class="label">CPU</span><span class="faint mono">{{ cpu.load1 }}</span></div>
          <div class="big"><strong>{{ cpu.cores }}</strong><span>核</span></div>
          <div class="bar"><i :style="{ width: Math.min(100, cpu.load1 / cpu.cores * 100) + '%' }"></i></div>
          <p class="faint sub">1 分钟负载 {{ cpu.load1 }} · 使用率 {{ cpu.percent }}%</p>
        </div>
      </div>

      <!-- 统计条 -->
      <div class="card counts">
        <div class="count"><b>{{ data.summary.installed }}</b><span>已安装</span></div>
        <div class="count"><b class="ok">{{ data.summary.recommended }}</b><span>推荐安装</span></div>
        <div class="count"><b class="warn">{{ data.summary.feasible }}</b><span>可以运行</span></div>
        <div class="count"><b class="bad">{{ data.summary.blocked }}</b><span>不可行</span></div>
        <div class="count note">
          <span class="faint">常驻基线 {{ data.baseline.vram_gb }} GB
            <template v-if="data.baseline.resident_running.length">
              （{{ data.baseline.resident_running.join('、') }}）
            </template>
          </span>
        </div>
      </div>

      <!-- 推荐组合 -->
      <div class="grid profiles">
        <div v-for="p in data.recommended_stack.profiles" :key="p.id" class="card profile">
          <div class="between">
            <h3>{{ p.label }}</h3>
            <span class="badge" :class="p.allow_evict ? 'badge-amber' : 'badge-jade'">
              {{ p.allow_evict ? '允许错峰' : '常驻共存' }}
            </span>
          </div>
          <div class="nums">
            <div><span class="faint">常驻</span><b>{{ p.resident_vram_gb }} GB</b></div>
            <div><span class="faint">峰值</span><b>{{ p.allow_evict ? p.peak_evict_gb : p.peak_coexist_gb }} GB</b></div>
            <div><span class="faint">余量</span><b>{{ p.allow_evict ? p.margin_evict_gb : p.margin_coexist_gb }} GB</b></div>
          </div>
          <div class="tags">
            <span v-for="s in p.resident" :key="s" class="tag dark">{{ s }}</span>
          </div>
          <div class="tags">
            <span v-for="s in (p.allow_evict ? p.on_demand_evict : p.on_demand_coexist)"
                  :key="s" class="tag">{{ s }}</span>
          </div>
        </div>
      </div>

      <!-- 压力表 -->
      <div class="card table-wrap">
        <div class="card-head between">
          <h3>服务压力评估</h3>
          <span class="faint">按结论与压力排序</span>
        </div>
        <table>
          <thead>
            <tr>
              <th>服务</th><th>类型</th><th>固有</th><th>叠加</th>
              <th>瓶颈</th><th>结论</th><th>需释放</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in shown" :key="a.service_id">
              <td>
                <div class="row namecell">
                  <ServiceLogo :id="a.service_id" :name="a.name" :size="24" />
                  <div>
                    <div class="name">{{ a.name }}</div>
                    <div class="faint tiny">{{ a.description }}</div>
                  </div>
                </div>
              </td>
              <td class="faint">{{ a.service_class === 'resident' ? '常驻' : '按需' }}</td>
              <td><span class="badge" :class="levelClass(a.intrinsic_level)">{{ a.intrinsic_level }} {{ a.intrinsic_label }}</span></td>
              <td><span class="badge" :class="levelClass(a.contextual_level)">{{ a.contextual_level }} {{ a.contextual_label }}</span></td>
              <td class="mono faint">{{ a.binding_resource }}</td>
              <td><span class="badge" :class="verdictClass(a.verdict)">{{ a.verdict_label }}</span></td>
              <td class="mono faint">{{ a.requires_release ? a.release_gb + ' G' : '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <p class="faint foot">{{ data.recommended_stack.note }}</p>
    </template>
  </div>
</template>

<style scoped>
.stats { grid-template-columns: repeat(4, 1fr); }
.stat { padding: 18px; display: flex; flex-direction: column; gap: 10px; }
.label { font-size: 13px; color: var(--muted); }
.big { display: flex; align-items: baseline; gap: 5px; }
.big strong { font-size: 26px; font-weight: 600; letter-spacing: -0.02em; }
.big span { font-size: 12px; color: var(--faint); }
.sub { font-size: 11.5px; }

.counts {
  display: flex; align-items: center; gap: 34px;
  padding: 16px 20px; flex-wrap: wrap;
}
.count { display: flex; align-items: baseline; gap: 6px; }
.count b { font-size: 20px; font-weight: 600; }
.count span { font-size: 12px; color: var(--muted); }
.count b.ok { color: var(--accent); }
.count b.warn { color: var(--amber); }
.count b.bad { color: var(--red); }
.count.note { margin-left: auto; }

.profiles { grid-template-columns: 1fr 1fr; }
.profile { padding: 20px; display: flex; flex-direction: column; gap: 14px; }
.nums { display: flex; gap: 26px; }
.nums div { display: flex; flex-direction: column; gap: 2px; }
.nums b { font-size: 17px; font-weight: 600; }
.nums span { font-size: 11px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; }
.tag {
  font-size: 11.5px; padding: 3px 8px; border-radius: 6px;
  background: #f1efe8; color: var(--ink-2); font-family: var(--font-mono);
}
.tag.dark { background: var(--dark); color: var(--jade); }

.table-wrap { overflow: hidden; }
.card-head { padding: 16px 20px; border-bottom: 1px solid var(--line); }
.name { font-weight: 500; margin-bottom: 2px; }
.namecell { align-items: center; gap: 10px; }
.tiny { font-size: 11.5px; }

.err { padding: 16px; color: var(--red); background: var(--red-soft); }
.foot { font-size: 12px; line-height: 1.7; }

@media (max-width: 1080px) {
  .stats { grid-template-columns: 1fr 1fr; }
  .profiles { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .stats { grid-template-columns: 1fr; }
  .count.note { margin-left: 0; }
}
</style>
