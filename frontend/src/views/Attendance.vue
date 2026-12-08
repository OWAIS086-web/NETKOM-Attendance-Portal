<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { api, ymd, sourceLabel } from '../api'

const people = ref([])
const selected = ref([])          // empty = everyone
const search = ref('')
const period = ref('month')       // week | month | year | custom
const anchor = ref(new Date())
const customStart = ref(ymd(new Date(Date.now() - 29 * 864e5)))
const customEnd = ref(ymd(new Date()))
const report = ref(null)
const error = ref('')
const loading = ref(false)

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

const range = computed(() => {
  const a = anchor.value
  if (period.value === 'week') {
    const s = new Date(a); s.setDate(a.getDate() - ((a.getDay() + 6) % 7))
    const e = new Date(s); e.setDate(s.getDate() + 6)
    return [s, e]
  }
  if (period.value === 'month') return [new Date(a.getFullYear(), a.getMonth(), 1), new Date(a.getFullYear(), a.getMonth() + 1, 0)]
  if (period.value === 'year') return [new Date(a.getFullYear(), 0, 1), new Date(a.getFullYear(), 11, 31)]
  return [new Date(customStart.value + 'T00:00:00'), new Date(customEnd.value + 'T00:00:00')]
})
const title = computed(() => {
  const [s, e] = range.value
  if (period.value === 'year') return String(s.getFullYear())
  if (period.value === 'month') return `${MONTHS[s.getMonth()]} ${s.getFullYear()}`
  return `${ymd(s)} → ${ymd(e)}`
})

function shift(dir) {
  const a = new Date(anchor.value)
  if (period.value === 'week') a.setDate(a.getDate() + 7 * dir)
  else if (period.value === 'month') a.setMonth(a.getMonth() + dir, 1)
  else a.setFullYear(a.getFullYear() + dir)
  anchor.value = a
}

const filtered = computed(() => people.value.filter((p) => p.name.toLowerCase().includes(search.value.toLowerCase())))
const query = computed(() => {
  const [s, e] = range.value
  const ids = selected.value.length ? `&person_ids=${selected.value.join(',')}` : ''
  return `start=${ymd(s)}&end=${ymd(e)}${ids}`
})

async function load() {
  error.value = ''
  loading.value = true
  try {
    report.value = await api.get(`/api/attendance/report?${query.value}`)
  } catch (e) {
    error.value = e.message
    report.value = null
  } finally {
    loading.value = false
  }
}

const dayList = computed(() => {
  const [s, e] = range.value
  const out = []
  for (let d = new Date(s); d <= e && out.length < 400; d.setDate(d.getDate() + 1)) out.push(ymd(d))
  return out
})
const monthly = computed(() => period.value === 'year' || dayList.value.length > 62)
const monthKeys = computed(() => {
  const seen = []
  for (const d of dayList.value) if (!seen.includes(d.slice(0, 7))) seen.push(d.slice(0, 7))
  return seen
})
const today = ymd(new Date())

function presentSet(p) { return new Set(p.records.map((r) => r.day)) }
function monthCount(p, key) { return p.records.filter((r) => r.day.startsWith(key)).length }

async function download() {
  const blob = await api.blob(`/api/attendance/export.csv?${query.value}`)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `attendance_${ymd(range.value[0])}_${ymd(range.value[1])}.csv`
  a.click()
}

const single = computed(() => (report.value?.people.length === 1 ? report.value.people[0] : null))
const ppeText = (p) => (p ? ['helmet', 'safety_jacket', 'blue_shirt', 'safety_shoes'].map((k) => (p[k] ? '✔' : '✘')).join(' ') : '')

onMounted(async () => {
  people.value = await api.get('/api/people')
  load()
})
watch([range, selected], load, { deep: true })
</script>

<template>
  <div class="panel">
    <h2>Attendance records</h2>
    <div class="toolbar">
      <div class="seg">
        <button v-for="p in ['week', 'month', 'year', 'custom']" :key="p" :class="{ on: period === p }" @click="period = p">
          {{ p[0].toUpperCase() + p.slice(1) }}
        </button>
      </div>
      <div v-if="period !== 'custom'" class="nav">
        <button class="ghost" aria-label="Previous" @click="shift(-1)">◀</button>
        <b>{{ title }}</b>
        <button class="ghost" aria-label="Next" @click="shift(1)">▶</button>
      </div>
      <div v-else class="nav dates">
        <input type="date" v-model="customStart" aria-label="Start date" /><span class="muted">to</span><input type="date" v-model="customEnd" aria-label="End date" />
      </div>
      <button class="ghost csv" :disabled="!report" @click="download">Download CSV</button>
    </div>
  </div>

  <div class="layout">
    <div class="panel">
      <h3>People</h3>
      <input v-model="search" placeholder="Search…" style="width: 100%; margin-bottom: 8px" />
      <button class="ghost" style="width: 100%; margin-bottom: 8px" @click="selected = []">
        {{ selected.length ? `Clear selection (${selected.length})` : 'Everyone selected' }}
      </button>
      <div class="list">
        <label v-for="p in filtered" :key="p.id"><input type="checkbox" :value="p.id" v-model="selected" /> {{ p.name }}</label>
      </div>
      <p class="muted" style="font-size: 12px">Tick one person for their detailed log, or several to compare.</p>
    </div>

    <div>
      <p v-if="error" class="err">{{ error }}</p>
      <p v-if="loading" class="muted">Loading…</p>
      <template v-if="report">
        <div class="panel">
          <h3>Summary</h3>
          <p v-if="!report.people.length" class="muted">No people.</p>
          <div v-else class="summary-wrap"><table>
            <thead><tr><th>Name</th><th>Present</th><th class="hide-sm">Days in range</th><th>Attendance</th></tr></thead>
            <tbody>
              <tr v-for="p in report.people" :key="p.id">
                <td>{{ p.name }}</td><td>{{ p.present }}<span class="show-sm muted">/{{ report.days }}</span></td><td class="hide-sm">{{ report.days }}</td>
                <td><div class="bar"><i :style="{ width: p.percent + '%' }" /></div> {{ p.percent }}%</td>
              </tr>
            </tbody>
          </table></div>
        </div>

        <div v-if="report.people.length" class="panel scroll">
          <h3>{{ monthly ? 'By month' : 'By day' }}</h3>
          <table class="gridtable">
            <thead>
              <tr>
                <th>Name</th>
                <template v-if="monthly"><th v-for="m in monthKeys" :key="m">{{ MONTHS[+m.slice(5) - 1] }} {{ m.slice(2, 4) }}</th></template>
                <template v-else><th v-for="d in dayList" :key="d" :class="{ today: d === today }">{{ d.slice(8) }}</th></template>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in report.people" :key="p.id">
                <td>{{ p.name }}</td>
                <template v-if="monthly"><td v-for="m in monthKeys" :key="m">{{ monthCount(p, m) || '–' }}</td></template>
                <template v-else>
                  <td v-for="d in dayList" :key="d" :class="presentSet(p).has(d) ? 'yes' : d <= today ? 'no' : 'future'">
                    {{ presentSet(p).has(d) ? '✔' : '' }}
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="single" class="panel">
          <h3>{{ single.name }}: log</h3>
          <p v-if="!single.records.length" class="muted">No attendance in this range.</p>
          <div v-else class="summary-wrap"><table>
            <thead><tr><th>Date</th><th>Check-in</th><th>Source</th><th>Helmet · Jacket · Shirt · Shoes</th></tr></thead>
            <tbody>
              <tr v-for="r in single.records" :key="r.day">
                <td>{{ r.day }}</td><td>{{ r.check_in.slice(11, 16) }}</td><td>{{ sourceLabel(r.source) }}</td><td>{{ single.work_location === 'inside' ? 'Office · not required' : ppeText(r.ppe) }}</td>
              </tr>
            </tbody>
          </table></div>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 16px; align-items: start; }
@media (max-width: 900px) { .layout { grid-template-columns: minmax(0, 1fr); } .list { max-height: 180px; } }
.list { max-height: 420px; overflow: auto; display: flex; flex-direction: column; gap: 6px; }
.scroll { overflow-x: auto; }
.bar { display: inline-block; width: 90px; height: 8px; background: #0b1220; border-radius: 4px; vertical-align: middle; margin-right: 6px; }
.bar i { display: block; height: 100%; background: var(--ok); border-radius: 4px; }
.gridtable th, .gridtable td { text-align: center; padding: 4px 6px; min-width: 26px; font-size: 12px; }
.gridtable td:first-child, .gridtable th:first-child { text-align: left; white-space: nowrap; position: sticky; left: 0; background: var(--panel); }
.gridtable td.yes { background: #14532d; color: #86efac; }
.gridtable td.no { background: #3b1219; }
.gridtable th.today { color: var(--acc); }
.summary-wrap { overflow-x: auto; }
.show-sm { display: none; }
@media (max-width: 640px) { .hide-sm { display: none; } .show-sm { display: inline; } .bar { width: 60px; } }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.seg { display: inline-flex; padding: 3px; border-radius: 12px; border: 1px solid var(--line); background: #071a1c; }
.seg button { background: transparent; color: var(--muted); padding: 7px 14px; border-radius: 9px; }
.seg button.on { background: linear-gradient(180deg, #5eead4, #14b8a6); color: #042f2e; }
.nav { display: flex; align-items: center; gap: 8px; }
.nav b { min-width: 120px; text-align: center; white-space: nowrap; }
.nav.dates input { min-width: 0; }
.csv { margin-left: auto; }
@media (max-width: 640px) {
  .seg { display: flex; width: 100%; } .seg button { flex: 1; padding: 8px 4px; }
  .nav { width: 100%; justify-content: space-between; } .nav.dates input { flex: 1; }
  .csv { width: 100%; margin-left: 0; }
}
@media (max-width: 640px) { .panel .row > button { padding: 7px 10px; font-size: 13px; } }
</style>
