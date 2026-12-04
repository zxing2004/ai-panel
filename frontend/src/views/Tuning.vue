<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'

const data = ref(null)
const loading = ref(true)
const applying = ref('')
const toast = ref('')
const error = ref('')
const lastResult = ref(null)

function flash(msg) {
  toast.value = msg
  setTimeout(() => { toast.value = '' }, 4500)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.tuningInspect()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function applyProfile(p) {
  applying.value = p.id
  try {
    const r = await api.tuningApply({ profile: p.id })
    lastResult.value = r
    flash(r.ok ? `已应用「${p.label}」` : '部分项应用失败，请查看明细')
    await load()
  } catch (e) {
    flash('应用失败：' + e.message)
  } finally {
    applying.value = ''
  }
}

async function applySingle(item) {
  if (!item.recommend) return
  applying.value = item.id
  try {
    const r = await api.tuningApply({ items: { [item.id]: item.recommend } })
    lastResult.value = r
    flash(r.ok ? `${item.label} 已设为 ${item.recommend}` : '应用失败')
    await load()
  } catch (e) {
    flash('应用失败：' + e.message)
  } finally {
    applying.value = ''
  }
}

const isRoot = computed(() => data.value?.is_root === true)
const drift = computed(() =>
  (data.value?.items || []).filter(i => i.recommend && String(i.current) !== String(i.recommend)))

onMounted(load)
</script>

<template>
  <div class="stack">
    <div v-if="toast" class="card toast">{{ toast }}</div>
    <div v-if="error" class="card err">{{ error }}</div>

    <div v-if="data && !isRoot" class="card warnbox">
      <strong>当前面板以非 root 用户运行</strong>
      <p>调优接口会返回 403。写 /proc/sys、/sys 与 /etc/sysctl.d 均需特权，
        请将 systemd 单元的 <code>User=</code> 改为 <code>root</code> 后重启服务。</p>
    </div>

    <template v-if="data">
      <!-- 预设 -->
      <div class="grid profiles">
        <div v-for="p in data.profiles" :key="p.id" class="card prof">
          <div class="between">
            <h3>{{ p.label }}</h3>
            <span class="badge badge-gray">{{ Object.keys(p.items).length }} 项</span>
          </div>
          <p class="desc">{{ p.desc }}</p>
          <div class="tags">
            <span v-for="(v, k) in p.items" :key="k" class="tag mono">{{ k }}={{ v }}</span>
          </div>
          <button class="btn btn-primary btn-sm" :disabled="!isRoot || applying === p.id"
                  @click="applyProfile(p)">
            {{ applying === p.id ? '应用中…' : '应用此预设' }}
          </button>
        </div>
      </div>

      <p v-if="drift.length" class="faint drift">
        当前有 {{ drift.length }} 项与推荐值不一致，可直接在下方逐项应用。
      </p>

      <!-- 明细 -->
      <div class="card table-wrap">
        <div class="card-head between">
          <h3>调优项明细</h3>
          <button class="btn btn-sm" @click="load" :disabled="loading">刷新</button>
        </div>
        <table>
          <thead>
            <tr><th>调优项</th><th>当前值</th><th>推荐值</th><th>持久</th><th>风险</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="i in data.items" :key="i.id">
              <td>
                <div class="name">{{ i.label }}</div>
                <div class="faint tiny mono">{{ i.id }}</div>
                <div class="faint why">{{ i.why }}</div>
              </td>
              <td>
                <span class="mono" :class="String(i.current) === String(i.recommend) ? 'ok' : 'diff'">
                  {{ i.current ?? '未读取' }}
                </span>
              </td>
              <td class="mono faint">{{ i.recommend }}</td>
              <td>
                <span class="badge" :class="i.persist ? 'badge-jade' : 'badge-gray'">
                  {{ i.persist ? '重启保留' : '临时' }}
                </span>
              </td>
              <td class="faint">{{ i.risk }}</td>
              <td>
                <button class="btn btn-sm" :disabled="!isRoot || applying === i.id"
                        @click="applySingle(i)">
                  {{ applying === i.id ? '…' : '应用' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 结果 -->
      <div v-if="lastResult" class="card result">
        <div class="between">
          <h3>最近一次应用结果</h3>
          <span class="badge" :class="lastResult.ok ? 'badge-jade' : 'badge-amber'">
            {{ lastResult.ok ? '全部成功' : '部分失败' }}
          </span>
        </div>
        <div class="diffs">
          <div v-for="r in lastResult.results" :key="r.id" class="diff-row">
            <span class="mono tiny">{{ r.id }}</span>
            <span class="mono">{{ lastResult.before[r.id] ?? '—' }}</span>
            <span class="arrow">→</span>
            <span class="mono">{{ lastResult.after[r.id] ?? '—' }}</span>
            <span class="badge" :class="r.ok ? 'badge-jade' : 'badge-red'">
              {{ r.ok ? '成功' : '失败' }}
            </span>
            <span class="faint tiny">{{ r.detail }}</span>
          </div>
        </div>
        <p class="faint tiny" v-if="lastResult.persisted?.written">
          已写入 {{ lastResult.persisted.path }}，重启后保留
        </p>
        <p class="faint tiny" v-if="lastResult.non_persistent?.length">
          以下项重启后恢复默认：{{ lastResult.non_persistent.join('、') }}
        </p>
      </div>
    </template>
    <p v-else-if="loading" class="faint">读取中…</p>
  </div>
</template>

<style scoped>
.profiles { grid-template-columns: repeat(3, 1fr); }
.prof { padding: 18px; display: flex; flex-direction: column; gap: 12px; }
.desc { font-size: 12.5px; color: var(--ink-2); line-height: 1.6; }
.tags { display: flex; flex-wrap: wrap; gap: 5px; }
.tag { font-size: 10.5px; padding: 3px 7px; border-radius: 6px; background: #f1efe8; color: var(--ink-2); }
.prof .btn { margin-top: auto; justify-content: center; }

.drift { font-size: 12px; }
.table-wrap { overflow: hidden; }
.card-head { padding: 14px 18px; border-bottom: 1px solid var(--line); }
.name { font-weight: 500; }
.why { font-size: 11.5px; line-height: 1.55; max-width: 420px; margin-top: 3px; }
.mono.ok { color: var(--accent); }
.mono.diff { color: var(--amber); }
.tiny { font-size: 11.5px; }

.result { padding: 18px; display: flex; flex-direction: column; gap: 12px; }
.diffs { display: flex; flex-direction: column; gap: 8px; }
.diff-row { display: flex; align-items: center; gap: 10px; font-size: 12px; flex-wrap: wrap; }
.arrow { color: var(--faint); }

.warnbox {
  padding: 16px 18px; background: var(--amber-soft);
  border-left: 3px solid var(--amber); color: var(--amber);
}
.warnbox p { font-size: 12.5px; margin-top: 6px; line-height: 1.6; }
.warnbox code { background: rgba(0,0,0,.06); padding: 1px 5px; border-radius: 4px; }

.toast { padding: 12px 16px; font-size: 13px; border-left: 3px solid var(--jade-2); background: var(--accent-soft); color: var(--accent-2); }
.err { padding: 16px; color: var(--red); background: var(--red-soft); }

@media (max-width: 1000px) { .profiles { grid-template-columns: 1fr; } }
</style>
