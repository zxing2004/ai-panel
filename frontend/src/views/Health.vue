<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'

const tab = ref('check')
const loading = ref(false)
const toast = ref('')
const error = ref('')

const report = ref(null)
const candidates = ref([])
const repairLog = ref([])
const busy = ref('')

const stateClass = (s) => ({
  healthy: 'badge-jade', degraded: 'badge-amber', stopped: 'badge-amber',
  broken: 'badge-red', external: 'badge-dark', unknown: 'badge-gray',
}[s] || 'badge-gray')

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 4200)
}

async function runCheck(autoRepair = false) {
  loading.value = true
  error.value = ''
  try {
    const d = await api.healthCheck(autoRepair)
    report.value = d
    if (autoRepair && d.repairs?.length) {
      flash(`巡检完成，执行了 ${d.repairs.length} 项自动修复`)
    } else {
      flash(`巡检完成：${d.summary.total} 个服务，${d.summary.unhealthy} 个异常`)
    }
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function doRepair(item, action) {
  busy.value = item.service_id + action
  try {
    const r = await api.repair(item.service_id, action)
    flash(r.ok ? `${item.name} 修复成功` : `修复未完成：${r.detail}`)
    await runCheck(false)
  } catch (e) {
    flash('修复失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

async function scan() {
  loading.value = true
  error.value = ''
  try {
    const d = await api.discoveryScan()
    candidates.value = d.items
    flash(`发现 ${d.total} 个候选，其中 ${d.adoptable} 个可纳管`)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function doAdopt(item, mode) {
  busy.value = item.service_id + mode
  try {
    await api.adopt(item.service_id, mode)
    flash(`${item.service_id} 已纳管（${mode === 'systemd' ? '转为 systemd' : '仅登记'}）`)
    await scan()
    await loadReport()
  } catch (e) {
    flash('纳管失败：' + e.message)
  } finally {
    busy.value = ''
  }
}

async function loadReport() {
  try {
    report.value = await api.healthReport()
    repairLog.value = (await api.repairLog()).items
  } catch (e) { /* 忽略 */ }
}

const results = computed(() => report.value?.results || report.value?.items || [])

onMounted(async () => {
  await loadReport()
})
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="card toast">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <div class="between">
      <div class="tabs">
        <button class="tab" :class="{ on: tab === 'check' }" @click="tab = 'check'">自检与修复</button>
        <button class="tab" :class="{ on: tab === 'discover' }" @click="tab = 'discover'; scan()">
          发现与纳管
        </button>
      </div>
      <div class="row" v-if="tab === 'check'">
        <button class="btn btn-sm" :disabled="loading" @click="runCheck(false)">
          {{ loading ? '巡检中…' : '立即巡检' }}
        </button>
        <button class="btn btn-primary btn-sm" :disabled="loading" @click="runCheck(true)">
          巡检并自动修复
        </button>
      </div>
      <button v-else class="btn btn-sm" :disabled="loading" @click="scan">重新扫描</button>
    </div>

    <!-- 自检 -->
    <template v-if="tab === 'check'">
      <div v-if="report" class="counts card">
        <div class="count"><b>{{ report.summary?.total ?? results.length }}</b><span>已纳管</span></div>
        <div class="count"><b class="bad">{{ report.summary?.unhealthy ?? 0 }}</b><span>状态异常</span></div>
        <div class="count"><b class="warn">{{ report.summary?.repairable ?? 0 }}</b><span>可修复</span></div>
        <div class="count note" v-if="report.checked_at">
          <span class="faint">巡检时间 {{ (report.checked_at || '').replace('T', ' ').slice(0, 19) }}</span>
        </div>
      </div>

      <div v-if="!results.length" class="card empty">
        暂无已纳管服务。请先到「发现与纳管」导入环境中已存在的服务。
      </div>

      <div v-for="r in results" :key="r.service_id" class="card svc">
        <div class="between">
          <div class="row">
            <h3>{{ r.name }}</h3>
            <span class="badge" :class="stateClass(r.state)">{{ r.state_label }}</span>
            <span class="faint mono tiny">得分 {{ r.score }}</span>
          </div>
          <div class="row">
            <button v-for="a in r.repair_actions" :key="a.action" class="btn btn-sm"
                    :class="a.level === 'L1' ? 'btn-primary' : ''"
                    :disabled="busy === r.service_id + a.action"
                    @click="doRepair(r, a.action)">
              {{ a.level }} {{ a.action }}
            </button>
          </div>
        </div>

        <div class="checks">
          <div v-for="c in r.checks" :key="c.name" class="chk" :class="c.status">
            <span class="dotc"></span>
            <span class="cname">{{ c.name }}</span>
            <span class="cdetail mono">{{ c.detail }}</span>
          </div>
        </div>

        <div v-if="r.issues.length" class="issues">
          <span v-for="i in r.issues" :key="i" class="issue">{{ i }}</span>
        </div>
      </div>

      <div v-if="repairLog.length" class="card table-wrap">
        <div class="card-head"><h3>修复记录</h3></div>
        <table>
          <thead><tr><th>时间</th><th>服务</th><th>动作</th><th>结果</th><th>详情</th></tr></thead>
          <tbody>
            <tr v-for="l in repairLog" :key="l.created_at + l.action">
              <td class="mono tiny">{{ (l.created_at || '').slice(11, 19) }}</td>
              <td>{{ l.service_id }}</td>
              <td class="mono tiny">{{ l.action }}</td>
              <td><span class="badge" :class="l.result === 'success' ? 'badge-jade' : 'badge-red'">
                {{ l.result === 'success' ? '成功' : '失败' }}</span></td>
              <td class="faint tiny">{{ l.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- 发现 -->
    <template v-else>
      <div v-if="!candidates.length" class="card empty">
        未发现可纳管的外部服务，或尚未扫描。
      </div>

      <div v-for="c in candidates" :key="c.label + c.source" class="card cand">
        <div class="between">
          <div class="row">
            <h3>{{ c.service_id || '未匹配' }}</h3>
            <span class="badge badge-gray">{{ c.source }}</span>
            <span class="badge" :class="c.confidence === 'high' ? 'badge-jade' : 'badge-amber'">
              匹配度 {{ c.confidence }}
            </span>
            <span v-if="c.state === 'stopped'" class="badge badge-amber">已安装未启动</span>
            <span v-if="c.registered" class="badge badge-dark">已纳管</span>
          </div>
          <div class="row">
            <template v-if="c.adoptable">
              <button class="btn btn-sm" :disabled="busy === c.service_id + 'external'"
                      @click="doAdopt(c, 'external')">仅登记</button>
              <button v-if="(c.source === 'process' && c.pid) || c.source === 'installed'"
                      class="btn btn-primary btn-sm"
                      :disabled="busy === c.service_id + 'systemd'"
                      @click="doAdopt(c, 'systemd')">转为 systemd 托管</button>
            </template>
          </div>
        </div>
        <div class="meta">
          <span v-if="c.port" class="mono">:{{ c.port }}</span>
          <span v-if="c.unit" class="mono">{{ c.unit }}</span>
          <span v-if="c.container" class="mono">{{ c.container }}</span>
          <span v-if="c.pid" class="faint mono">pid {{ c.pid }}</span>
        </div>
        <p v-if="c.cmdline" class="cmd mono">{{ c.cmdline }}</p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.tabs { display: flex; gap: 4px; }
.tab {
  padding: 7px 14px; border-radius: 999px; border: 1px solid transparent;
  background: transparent; color: var(--muted); font-size: 13px; cursor: pointer;
  font-family: inherit; transition: all .16s var(--ease);
}
.tab.on { background: var(--dark); color: var(--jade); }

.counts { display: flex; gap: 34px; padding: 16px 20px; flex-wrap: wrap; }
.count { display: flex; align-items: baseline; gap: 6px; }
.count b { font-size: 20px; font-weight: 600; }
.count span { font-size: 12px; color: var(--muted); }
.count b.bad { color: var(--red); }
.count b.warn { color: var(--amber); }
.count.note { margin-left: auto; }

.svc { padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }
.checks { display: flex; flex-direction: column; gap: 6px; }
.chk { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.dotc { width: 7px; height: 7px; border-radius: 50%; background: var(--faint); flex: none; }
.chk.ok .dotc { background: var(--jade-2); }
.chk.warn .dotc { background: var(--amber); }
.chk.fail .dotc { background: var(--red); }
.cname { width: 96px; color: var(--muted); flex: none; }
.cdetail { color: var(--ink-2); word-break: break-all; }

.issues { display: flex; gap: 8px; flex-wrap: wrap; }
.issue {
  font-size: 11.5px; padding: 4px 9px; border-radius: 6px;
  background: var(--red-soft); color: var(--red);
}

.cand { padding: 16px 18px; display: flex; flex-direction: column; gap: 10px; }
.meta { display: flex; gap: 12px; flex-wrap: wrap; font-size: 11.5px; }
.cmd {
  font-size: 11px; color: var(--muted); background: #f7f5ee;
  padding: 8px 10px; border-radius: 8px; word-break: break-all;
  max-height: 60px; overflow: hidden;
}

.empty { padding: 44px 20px; text-align: center; color: var(--muted); font-size: 13px; }
.table-wrap { overflow: hidden; }
.card-head { padding: 14px 18px; border-bottom: 1px solid var(--line); }
.tiny { font-size: 11.5px; }
.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }
</style>
