<script setup>
// Who was on site (seen in a group photo and recognised by face), with the gear in their latest photo.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ymd } from '../../api'
import { ITEMS } from './hse'

const day = ref(ymd(new Date()))
const d = ref(null)
const error = ref('')
const q = ref('')
const show = ref('all')
const showAbsent = ref(false)
const range = ref({ start: ymd(new Date(Date.now() - 6 * 864e5)), end: ymd(new Date()) })
let timer
async function load() {
  try { d.value = await api.get(`/api/hse/presence?day=${day.value}`); error.value = '' } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = setInterval(load, 30000) })
onBeforeUnmount(() => clearInterval(timer))
const hhmm = (s) => (s ? s.slice(11, 16) : '')
const rows = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (d.value?.present || []).filter((p) => (show.value === 'all' || (show.value === 'ok') === p.compliant)
    && (!s || p.name.toLowerCase().includes(s) || (p.employee_id || '').includes(s)))
})
async function exportCsv() {
  try {
    const blob = await api.blob(`/api/hse/presence.csv?start=${range.value.start}&end=${range.value.end}`)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `hse-present-${range.value.start}-${range.value.end}.csv`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
  } catch (e) { error.value = e.message }
}
</script>

<template>
  <div>
    <div class="page-head">
      <div><h1>Present</h1><p class="muted">Workers recognised in the HSE group's photos, with the gear in their latest photo of the day.</p></div>
      <input v-model="day" type="date" @change="load" />
    </div>
    <p v-if="error" class="err">{{ error }}</p>

    <template v-if="d">
      <div class="tiles">
        <div class="tile"><span>Present</span><b>{{ d.summary.present }}</b><small class="muted">of {{ d.summary.workers }} workers</small></div>
        <div class="tile good"><span>All gear on</span><b>{{ d.summary.compliant }}</b><small class="muted">{{ d.summary.present ? Math.round(100 * d.summary.compliant / d.summary.present) : 0 }}% of present</small></div>
        <div class="tile bad"><span>Missing gear</span><b>{{ d.summary.present - d.summary.compliant }}</b><small class="muted">need a reminder</small></div>
        <div class="tile"><span>Not seen</span><b>{{ d.summary.absent }}</b><small class="muted">{{ d.unknown_faces }} faces not recognised</small></div>
      </div>

      <div class="panel">
        <div class="row tools">
          <div class="seg">
            <button :class="{ on: show === 'all' }" @click="show = 'all'">All</button>
            <button :class="{ on: show === 'bad' }" @click="show = 'bad'">Missing gear</button>
            <button :class="{ on: show === 'ok' }" @click="show = 'ok'">All gear</button>
          </div>
          <span class="grow" />
          <input v-model="q" placeholder="Search name or employee ID" />
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Worker</th><th>First seen</th><th>Last seen</th><th v-for="[k, label, ico] in ITEMS" :key="k" :title="label">{{ ico }} <span class="hide-sm">{{ label }}</span></th><th>Status</th><th /></tr></thead>
            <tbody>
              <tr v-for="p in rows" :key="p.worker_id">
                <td><b>{{ p.name }}</b><small v-if="p.employee_id" class="muted block">{{ p.employee_id }}</small></td>
                <td>{{ hhmm(p.first_seen) }}</td>
                <td>{{ hhmm(p.last_seen) }} <small class="muted">· {{ p.photos }} photo{{ p.photos > 1 ? 's' : '' }}</small></td>
                <td v-for="[k] in ITEMS" :key="k"><span class="dot" :class="p.ppe[k] ? 'yes' : 'no'">{{ p.ppe[k] ? '✓' : '✗' }}</span></td>
                <td><span class="badge" :class="p.compliant ? 'ok' : 'bad'">{{ p.compliant ? 'All gear' : 'Missing ' + p.missing.length }}</span></td>
                <td><router-link :to="`/hse/photos?photo=${p.photo_id}`">Photo</router-link></td>
              </tr>
              <tr v-if="!rows.length"><td :colspan="8" class="muted empty">No workers recognised on this day yet.</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="panel">
        <button class="ghost" @click="showAbsent = !showAbsent">{{ showAbsent ? 'Hide' : 'Show' }} workers not seen ({{ d.absent.length }})</button>
        <div v-if="showAbsent" class="chips">
          <span v-for="a in d.absent" :key="a.worker_id" class="chip">{{ a.name }}<small v-if="a.employee_id" class="muted"> {{ a.employee_id }}</small></span>
        </div>
      </div>

      <div class="panel">
        <h3>Download</h3>
        <div class="row">
          <label class="muted">From <input v-model="range.start" type="date" /></label>
          <label class="muted">To <input v-model="range.end" type="date" /></label>
          <button @click="exportCsv">Download CSV (Excel)</button>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.page-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0; }
.page-head p { margin: 4px 0 0; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 16px; }
.tile { display: flex; flex-direction: column; gap: 2px; padding: 16px; border-radius: 16px; border: 1px solid var(--line);
  background: linear-gradient(160deg, rgba(251,191,36,.08), rgba(8,26,28,.9)); }
.tile span { color: var(--muted); font-size: 13px; }
.tile b { font-size: 32px; line-height: 1.1; }
.tile.good b { color: #4ade80; } .tile.bad b { color: #fb7185; }
.tools { margin-bottom: 12px; }
.grow { flex: 1; }
.seg { display: inline-flex; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.seg button { background: transparent; color: var(--muted); border-radius: 0; font-weight: 500; }
.seg button.on { background: rgba(251,191,36,.16); color: #fcd34d; }
.table-wrap { overflow-x: auto; }
th { text-align: left; color: var(--muted); font-weight: 600; padding: 8px; white-space: nowrap; }
td { padding: 8px; border-top: 1px solid var(--line); white-space: nowrap; }
.block { display: block; }
.dot { display: inline-grid; place-items: center; width: 24px; height: 24px; border-radius: 50%; font-weight: 700; font-size: 13px; }
.dot.yes { background: #14532d; color: #86efac; } .dot.no { background: #4c0519; color: #fda4af; }
.empty { text-align: center; padding: 24px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.chip { padding: 4px 10px; border-radius: 999px; border: 1px solid var(--line); font-size: 13px; }
@media (max-width: 700px) { .hide-sm { display: none; } }
</style>
