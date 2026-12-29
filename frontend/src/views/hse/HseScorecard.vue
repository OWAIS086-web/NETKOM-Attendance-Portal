<script setup>
// Every worker, every site day, out of 5: 1 for being present (seen in a group photo) + 1 for each gear item
// (helmet, safety jacket, blue shirt, safety shoes) in their latest photo that day. Absent on a site day = 0.
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api'
import { ITEMS } from './hse'

const view = ref('days')                 // 'days' (day by day) or 'months'
const months = ref(6)
const mo = ref(null)
const days = ref(90)
const d = ref(null)
const error = ref('')
const q = ref('')
const sort = ref('low')
const open = ref(null)
const busy = ref(false)
async function load() {
  busy.value = true
  try { d.value = await api.get(`/api/hse/scorecard?days=${days.value}`); error.value = '' } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(load)
const pick = (n) => { days.value = n; open.value = null; load() }
async function loadMonths() {
  busy.value = true
  try { mo.value = await api.get(`/api/hse/scorecard/monthly?months=${months.value}`); error.value = '' } catch (e) { error.value = e.message } finally { busy.value = false }
}
const pickMonths = (n) => { months.value = n; loadMonths() }
const show = (v) => { view.value = v; if (v === 'months' && !mo.value) loadMonths() }
const monthName = (k) => new Date(k + '-01T00:00').toLocaleDateString([], { month: 'short', year: 'numeric' })
const mrows = computed(() => {
  const s = q.value.trim().toLowerCase()
  const list = (mo.value?.workers || []).filter((w) => !s || w.name.toLowerCase().includes(s) || (w.employee_id || '').toLowerCase().includes(s))
  const pct = (w) => w.percent ?? -1
  return [...list].sort(sort.value === 'name' ? (a, b) => a.name.localeCompare(b.name)
    : sort.value === 'high' ? (a, b) => pct(b) - pct(a) || a.name.localeCompare(b.name)
      : (a, b) => pct(a) - pct(b) || a.name.localeCompare(b.name))
})

const rows = computed(() => {
  const s = q.value.trim().toLowerCase()
  const list = (d.value?.workers || []).filter((w) => !s || w.name.toLowerCase().includes(s) || (w.employee_id || '').toLowerCase().includes(s))
  const pct = (w) => w.percent ?? -1
  return [...list].sort(sort.value === 'name' ? (a, b) => a.name.localeCompare(b.name)
    : sort.value === 'high' ? (a, b) => pct(b) - pct(a) || a.name.localeCompare(b.name)
      : (a, b) => pct(a) - pct(b) || a.name.localeCompare(b.name))
})
const team = computed(() => {
  const ws = (d.value?.workers || []).filter((w) => w.percent !== null)
  const pts = ws.reduce((a, w) => a + w.points, 0), max = ws.reduce((a, w) => a + w.max, 0)
  return { percent: max ? Math.round(100 * pts / max) : 0, top: ws.filter((w) => w.percent >= 90).length,
           low: ws.filter((w) => w.percent < 60).length, workers: ws.length }
})
const level = (p) => (p === null || p === undefined ? '' : p >= 90 ? 'top' : p >= 60 ? 'mid' : 'low')
const fmt = (day) => new Date(day + 'T00:00').toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })
const itemPct = (w, k) => (w.present_days ? Math.round(100 * w.items[k] / w.present_days) : 0)
const history = (w) => [...d.value.site_days].reverse().map((day) => ({ day, ...w.days[day] }))

async function exportCsv() {
  try {
    const monthly = view.value === 'months'
    const blob = await api.blob(monthly ? `/api/hse/scorecard/monthly.csv?months=${months.value}` : `/api/hse/scorecard.csv?days=${days.value}`)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = monthly ? `hse-monthly-${months.value}-months.csv` : `hse-scorecard-${d.value.start}-${d.value.end}.csv`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
  } catch (e) { error.value = e.message }
}
</script>

<template>
  <div>
    <div class="page-head">
      <div><h1>Scorecard</h1>
        <p class="muted">Each site day, every worker scores out of <b>5</b>: 1 for being present + 1 for each gear item
          (⛑️ 🦺 👕 🥾) in their latest photo. Not seen on a site day = 0.</p></div>
      <div class="row head-tools">
        <div class="seg">
          <button :class="{ on: view === 'days' }" @click="show('days')">Day by day</button>
          <button :class="{ on: view === 'months' }" @click="show('months')">Monthly</button>
        </div>
        <div v-if="view === 'days'" class="seg">
          <button v-for="n in [7, 30, 90]" :key="n" :class="{ on: days === n }" @click="pick(n)">{{ n }} days</button>
        </div>
        <div v-else class="seg">
          <button v-for="n in [3, 6, 12]" :key="n" :class="{ on: months === n }" @click="pickMonths(n)">{{ n }} months</button>
        </div>
        <button class="ghost" :disabled="view === 'days' ? !d : !mo" @click="exportCsv">Download CSV (Excel)</button>
      </div>
    </div>
    <p v-if="error" class="err">{{ error }}</p>

    <template v-if="view === 'days' && d">
      <div class="tiles">
        <div class="tile"><span>Site days</span><b>{{ d.site_days.length }}</b><small class="muted">days with group photos, {{ fmt(d.start) }} – {{ fmt(d.end) }}</small></div>
        <div class="tile" :class="level(team.percent)"><span>Team score</span><b>{{ team.percent }}%</b><small class="muted">of all possible points</small></div>
        <div class="tile top"><span>90% and above</span><b>{{ team.top }}</b><small class="muted">of {{ team.workers }} workers</small></div>
        <div class="tile low"><span>Below 60%</span><b>{{ team.low }}</b><small class="muted">need follow-up</small></div>
      </div>

      <div class="panel">
        <div class="row tools">
          <div class="seg">
            <button :class="{ on: sort === 'low' }" @click="sort = 'low'">Lowest first</button>
            <button :class="{ on: sort === 'high' }" @click="sort = 'high'">Highest first</button>
            <button :class="{ on: sort === 'name' }" @click="sort = 'name'">Name</button>
          </div>
          <span class="grow" />
          <input v-model="q" placeholder="Search name or employee ID" />
        </div>
        <p v-if="!d.site_days.length" class="muted empty">No group photos in these {{ days }} days yet.</p>
        <div v-else class="table-wrap">
          <table>
            <thead><tr>
              <th>Worker</th><th>Score</th><th title="Average points per site day">Avg /5</th><th>Present</th>
              <th v-for="[k, label, ico] in ITEMS" :key="k" :title="label + ': share of present days with it'">{{ ico }}</th>
              <th>Day by day <small class="muted">(oldest → newest)</small></th>
            </tr></thead>
            <tbody>
              <template v-for="w in rows" :key="w.worker_id">
                <tr class="main" :class="{ open: open === w.worker_id }" @click="open = open === w.worker_id ? null : w.worker_id">
                  <td><b>{{ w.name }}</b><small v-if="w.employee_id" class="muted block">{{ w.employee_id }}</small></td>
                  <td>
                    <div class="score" :class="level(w.percent)">
                      <b>{{ w.percent }}%</b><span class="bar"><i :style="{ width: w.percent + '%' }" /></span>
                    </div>
                    <small class="muted">{{ w.points }} / {{ w.max }} points</small>
                  </td>
                  <td><b>{{ w.avg }}</b></td>
                  <td>{{ w.present_days }}<small class="muted"> / {{ d.site_days.length }}</small>
                    <small class="muted block">{{ w.full_days }} × 5/5</small></td>
                  <td v-for="[k] in ITEMS" :key="k"><span :class="['pct', level(w.present_days ? itemPct(w, k) : null)]">{{ w.present_days ? itemPct(w, k) + '%' : '—' }}</span></td>
                  <td>
                    <div class="strip">
                      <i v-for="day in d.site_days" :key="day" :class="'s' + w.days[day].score"
                         :title="`${fmt(day)}: ${w.days[day].present ? w.days[day].score + '/5' + (w.days[day].missing.length ? ' · missing ' + w.days[day].missing.join(', ') : ' · all gear') : 'not seen (0/5)'}`" />
                    </div>
                  </td>
                </tr>
                <tr v-if="open === w.worker_id" class="detail">
                  <td :colspan="9">
                    <div class="days">
                      <div v-for="h in history(w)" :key="h.day" class="day" :class="'s' + h.score">
                        <div class="dh"><b>{{ fmt(h.day) }}</b><span class="pts">{{ h.score }}/5</span></div>
                        <div class="marks">
                          <span class="mk" :class="h.present ? 'yes' : 'no'" title="Present">🙋</span>
                          <span v-for="[k, label, ico] in ITEMS" :key="k" class="mk" :class="h.present && h.ppe[k] ? 'yes' : 'no'" :title="label">{{ ico }}</span>
                        </div>
                        <router-link v-if="h.photo_id" class="ph" :to="`/hse/photos?photo=${h.photo_id}`">Photo</router-link>
                        <small v-else class="muted ph">Not seen</small>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
              <tr v-if="!rows.length"><td :colspan="9" class="muted empty">No workers match.</td></tr>
            </tbody>
          </table>
        </div>
        <div class="legend muted">
          <span v-for="n in [0, 1, 2, 3, 4, 5]" :key="n"><i :class="'s' + n" /> {{ n }}/5</span>
          <span>· Click a worker to see every day's 5 marks</span>
        </div>
      </div>
    </template>
    <template v-if="view === 'months' && mo">
      <div class="panel">
        <p class="muted small">Each month adds up the worker's daily 5/5 marks (present + ⛑️ 🦺 👕 🥾) over that month's site days;
          a site day they were not seen counts 0. {{ monthName(mo.months[mo.months.length - 1].month) }} is so far.</p>
        <div class="row tools">
          <div class="seg">
            <button :class="{ on: sort === 'low' }" @click="sort = 'low'">Lowest first</button>
            <button :class="{ on: sort === 'high' }" @click="sort = 'high'">Highest first</button>
            <button :class="{ on: sort === 'name' }" @click="sort = 'name'">Name</button>
          </div>
          <span class="grow" />
          <input v-model="q" placeholder="Search name or employee ID" />
        </div>
        <div class="table-wrap mscroll">
          <table class="months">
            <thead>
              <tr>
                <th class="stick">Worker</th><th>Overall</th>
                <th v-for="m in mo.months" :key="m.month" class="mh">{{ monthName(m.month) }}<small class="muted block">{{ m.site_days }} site days</small></th>
              </tr>
              <tr class="team">
                <td class="stick"><b>Whole team</b></td><td />
                <td v-for="m in mo.months" :key="m.month"><span v-if="m.team_percent !== null" :class="['mcell', level(m.team_percent)]">{{ m.team_percent }}%</span><span v-else class="muted">—</span></td>
              </tr>
            </thead>
            <tbody>
              <tr v-for="w in mrows" :key="w.worker_id">
                <td class="stick"><b>{{ w.name }}</b><small v-if="w.employee_id" class="muted block">{{ w.employee_id }}</small></td>
                <td><span v-if="w.percent !== null" :class="['mcell', level(w.percent)]">{{ w.percent }}%</span><span v-else class="muted">—</span></td>
                <td v-for="m in mo.months" :key="m.month" :title="w.months[m.month].site_days ? `${w.months[m.month].points}/${w.months[m.month].max} points · present ${w.months[m.month].present_days} of ${w.months[m.month].site_days} days · ${w.months[m.month].full_days} × 5/5` : 'No site days'">
                  <template v-if="w.months[m.month].site_days">
                    <span :class="['mcell', level(w.months[m.month].percent)]">{{ w.months[m.month].percent }}%</span>
                    <small class="muted block">{{ w.months[m.month].avg }}/5 · {{ w.months[m.month].present_days }}d</small>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
              </tr>
              <tr v-if="!mrows.length"><td :colspan="mo.months.length + 2" class="muted empty">No workers match.</td></tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">Each cell: month score % · average points a site day (out of 5) · days present. Scroll sideways for more months.</p>
      </div>
    </template>
    <p v-if="busy && !(view === 'days' ? d : mo)" class="muted">Loading…</p>
  </div>
</template>

<style scoped>
.page-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0; }
.page-head p { margin: 4px 0 0; max-width: 640px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 16px; }
.tile { display: flex; flex-direction: column; gap: 2px; padding: 16px; border-radius: 16px; border: 1px solid var(--line);
  background: linear-gradient(160deg, rgba(251,191,36,.08), rgba(8,26,28,.9)); }
.tile span { color: var(--muted); font-size: 13px; }
.tile b { font-size: 32px; line-height: 1.1; }
.tile.top b { color: #4ade80; } .tile.mid b { color: #fcd34d; } .tile.low b { color: #fb7185; }
.tools { margin-bottom: 12px; }
.grow { flex: 1; }
.seg { display: inline-flex; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.seg button { background: transparent; color: var(--muted); border-radius: 0; font-weight: 500; }
.seg button.on { background: rgba(251,191,36,.16); color: #fcd34d; }
button.ghost { background: transparent; color: var(--text); border: 1px solid var(--line); }
.table-wrap { overflow-x: auto; }
th { text-align: left; color: var(--muted); font-weight: 600; padding: 8px; white-space: nowrap; }
td { padding: 8px; border-top: 1px solid var(--line); white-space: nowrap; vertical-align: middle; }
tr.main { cursor: pointer; } tr.main:hover td, tr.main.open td { background: rgba(251,191,36,.05); }
.block { display: block; }
.empty { text-align: center; padding: 24px; }
.score { display: flex; align-items: center; gap: 8px; }
.score b { min-width: 44px; }
.bar { width: 90px; height: 8px; border-radius: 99px; background: #0c2224; overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: 99px; transition: width .5s; }
.score.top b { color: #4ade80; } .score.top .bar i { background: #22c55e; }
.score.mid b { color: #fcd34d; } .score.mid .bar i { background: #f59e0b; }
.score.low b { color: #fb7185; } .score.low .bar i { background: #f43f5e; }
.pct { font-size: 13px; } .pct.top { color: #4ade80; } .pct.mid { color: #fcd34d; } .pct.low { color: #fb7185; }
.strip { display: flex; gap: 2px; flex-wrap: nowrap; }
.strip i, .legend i { display: inline-block; width: 9px; height: 18px; border-radius: 2px; }
.s0 { --c: #2a3335; } .s1 { --c: #9f1239; } .s2 { --c: #e11d48; } .s3 { --c: #f59e0b; } .s4 { --c: #84cc16; } .s5 { --c: #22c55e; }
.strip i, .legend i { background: var(--c); }
.legend { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; margin-top: 12px; font-size: 12px; }
.legend i { width: 10px; height: 10px; vertical-align: -1px; }
.detail td { background: rgba(0,0,0,.18); white-space: normal; }
.days { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
.day { border: 1px solid var(--line); border-top: 3px solid var(--c); border-radius: 10px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.dh { display: flex; justify-content: space-between; font-size: 13px; }
.pts { font-weight: 700; color: var(--c); }
.s0 .pts { color: var(--muted); }
.marks { display: flex; gap: 4px; }
.mk { width: 24px; height: 24px; border-radius: 6px; display: grid; place-items: center; font-size: 13px; border: 1px solid; }
.mk.yes { background: #14532d; border-color: #22c55e; } .mk.no { background: #2a0610; border-color: #7f1d1d; filter: grayscale(.8); opacity: .6; }
.ph { font-size: 12px; }
.small { font-size: 13px; }
.head-tools { gap: 8px; flex-wrap: wrap; }
.mscroll { max-width: 100%; }
table.months { border-collapse: separate; border-spacing: 0; }
.stick { position: sticky; left: 0; z-index: 1; background: var(--panel, #081a1c); min-width: 150px; }
.mh { text-align: center; min-width: 96px; }
table.months td { text-align: center; } table.months td.stick { text-align: left; }
tr.team td { background: rgba(251,191,36,.06); }
.mcell { display: inline-block; min-width: 52px; padding: 3px 8px; border-radius: 8px; font-weight: 700; }
.mcell.top { background: #14532d; color: #86efac; } .mcell.mid { background: #3b2a05; color: #fcd34d; } .mcell.low { background: #4c0519; color: #fda4af; }
@media (max-width: 700px) {
  .tiles { grid-template-columns: 1fr 1fr; } .tile b { font-size: 24px; } .tile { padding: 12px; }
  .stick { min-width: 110px; max-width: 140px; white-space: normal; }
  .page-head h1 { font-size: 26px; }
}
</style>
