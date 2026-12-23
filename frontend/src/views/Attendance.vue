<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { api, ymd, sourceLabel, download, hm, PPE_ITEMS } from '../api'
import { ask } from '../dialog'
import AuthMedia from '../components/AuthMedia.vue'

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

// Saved contacts (everyone who chatted with the bot), day by day as recorded from ConnectsPlus
const sc = ref(null)
const scSearch = ref('')
const scPeople = computed(() => (sc.value?.people || []).filter((p) =>
  (p.name + ' ' + p.phone).toLowerCase().includes(scSearch.value.toLowerCase())))
const SC_STATUS = { present: ['yes', '✔', 'Present'], not_out: ['yes', '✔', 'Present · not checked out'], absent: ['no', '✘', 'Not checked in'] }
const scCell = (p, d) => SC_STATUS[p.calendar[d]] || ['future', '', d <= today ? 'Not recorded' : '']
const scMonth = (p, key) => Object.entries(p.calendar).filter(([d, v]) => d.startsWith(key) && v !== 'absent').length
async function loadSaved() {
  const [s, e] = range.value
  try { sc.value = await api.get(`/api/attendance/saved-contacts?start=${ymd(s)}&end=${ymd(e)}`) } catch (e) { sc.value = null }
}

async function load() {
  error.value = ''
  loading.value = true
  loadSaved()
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

function monthCount(p, key) { return p.records.filter((r) => r.day.startsWith(key)).length }
// Day cell: status from the report calendar (present, absent, pending = today)
const STATUS = { present: ['yes', '✔', 'Present'], absent: ['no', '', 'Absent'], leave: ['leave', 'L', 'Leave (approved)'],
  pending: ['future', '', 'Today'] }
function cell(p, d) {
  const st = p.calendar[d]
  if (!st) return ['future', '', '']
  return STATUS[st] || ['future', '', st]
}
const fileName = (ext) => `attendance_${ymd(range.value[0])}_${ymd(range.value[1])}.${ext}`
function exportFile(kind) {
  const url = kind === 'xlsx' ? `/api/attendance/export.xlsx?${query.value}` : `/api/attendance/export.csv?${query.value}`
  download(url, kind === 'xlsx' ? fileName('xlsx').replace('attendance', 'payroll') : fileName('csv')).catch((e) => (error.value = e.message))
}

// The photo / video a check-in or check-out was made from
const proof = ref(null)   // { url, title }
const showProof = (p, r, which) => (proof.value = {
  url: `/api/attendance/proof/${r.id}/${which}`,
  title: `${p.name}, ${r.day}: check-${which} ${(which === 'in' ? r.check_in : r.check_out || '').slice(11, 16)}`,
})

const single = computed(() => (report.value?.people.length === 1 ? report.value.people[0] : null))
// HR edits a day's times, deletes a day, or adds a missing day (for the one person shown)
const edit = ref(null)            // { day, in, out, isNew }
const editMsg = ref('')
const startEdit = (r) => { edit.value = { day: r.day, in: r.check_in.slice(11, 16), out: r.check_out ? r.check_out.slice(11, 16) : '', isNew: false }; editMsg.value = '' }
const startAdd = () => { edit.value = { day: today, in: '09:00', out: '', isNew: true }; editMsg.value = '' }
async function saveEdit() {
  const e = edit.value
  error.value = ''
  try {
    if (!e.day || !e.in) throw new Error('Date and check-in time are needed')
    if (e.isNew && single.value.records.some((r) => r.day === e.day)) throw new Error(`${e.day} already has a record: use Edit on it`)
    await api.json('/api/attendance/manual', { person_id: single.value.id, day: e.day, check_in: e.in, check_out: e.out || null })
    editMsg.value = `${single.value.name}, ${e.day}: ${e.isNew ? 'added' : 'saved'}.`
    edit.value = null
    await load()
  } catch (err) { error.value = err.message }
}
async function removeDay(r) {
  if (!(await ask({ title: `Delete attendance on ${r.day}?`, message: `${single.value.name}'s check-in and check-out for this day are removed.`,
    details: ['The day may then count as absent.'], ok: 'Delete day', danger: true }))) return
  error.value = ''
  try {
    await api.del(`/api/attendance/${single.value.id}/${r.day}`)
    editMsg.value = `${single.value.name}, ${r.day}: deleted.`
    await load()
  } catch (err) { error.value = err.message }
}
const ppeText = (p) => (p ? PPE_ITEMS.filter((i) => i.key in p).map((i) => `${p[i.key] ? '✔' : '✘'} ${i.label}`).join(' · ') : 'No PPE check')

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
      
      <div class="csv row">
        <button class="ghost" :disabled="!report" @click="exportFile('csv')">CSV</button>
        <button :disabled="!report" @click="exportFile('xlsx')">Payroll Excel</button>
      </div>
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
      <div v-if="sc" class="panel scroll">
        <div class="row" style="justify-content: space-between; flex-wrap: wrap; gap: 8px">
          <h3>Saved contacts <small class="muted">(live from ConnectsPlus · {{ sc.people.length }} people)</small></h3>
          <input v-model="scSearch" placeholder="Search name or number" />
        </div>
        <p class="muted" style="font-size: 12px; margin-top: 0">Recorded every 10 minutes from ConnectsPlus, starting 23 Dec 2026. Empty days were not recorded.</p>
        <p v-if="!sc.people.length" class="muted">No saved contacts yet.</p>
        <table v-else class="gridtable">
          <thead>
            <tr>
              <th>Name</th><th>Present</th><th>Absent</th>
              <template v-if="monthly"><th v-for="m in monthKeys" :key="m">{{ MONTHS[+m.slice(5) - 1] }} {{ m.slice(2, 4) }}</th></template>
              <template v-else><th v-for="d in dayList" :key="d" :class="{ today: d === today }">{{ d.slice(8) }}</th></template>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in scPeople" :key="p.phone">
              <td :title="'+' + p.phone">{{ p.name }}</td>
              <td>{{ p.present }}</td><td :class="{ err: p.absent }">{{ p.absent }}</td>
              <template v-if="monthly"><td v-for="m in monthKeys" :key="m">{{ scMonth(p, m) || '–' }}</td></template>
              <template v-else>
                <td v-for="d in dayList" :key="d" :class="scCell(p, d)[0]" :title="scCell(p, d)[2]">{{ scCell(p, d)[1] }}</td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>

      <template v-if="report">
        <div class="panel">
          <h3>Face-scan summary</h3>
          <p v-if="!report.people.length" class="muted">No one registered with a face profile.</p>
          <div v-else class="summary-wrap"><table>
            <thead><tr><th>Name</th><th>Present</th><th class="hide-sm">Days</th><th class="hide-sm">Absent</th><th class="hide-sm">Leave</th>
              <th class="hide-sm">Hours</th><th>Attendance</th></tr></thead>
            <tbody>
              <tr v-for="p in report.people" :key="p.id">
                <td>{{ p.name }}</td>
                <td>{{ p.present }}<span class="show-sm muted">/{{ p.days }}</span></td><td class="hide-sm">{{ p.days }}</td>
                <td class="hide-sm" :class="{ err: p.absent }">{{ p.absent }}</td><td class="hide-sm">{{ p.leave_days }}</td>
                <td class="hide-sm">{{ hm(p.worked_min) }}</td>
                <td><div class="bar"><i :style="{ width: p.percent + '%' }" /></div> {{ p.percent }}%</td>
              </tr>
            </tbody>
          </table></div>
        </div>

        <div v-if="report.people.length" class="panel scroll">
          <h3>{{ monthly ? 'By month' : 'By day' }}</h3>
          <p v-if="!monthly" class="legend muted"><i class="yes" /> present <i class="no" /> absent <i class="leave" /> leave</p>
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
                  <td v-for="d in dayList" :key="d" :class="cell(p, d)[0]" :title="cell(p, d)[2]">{{ cell(p, d)[1] }}</td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="single" class="panel">
          <div class="loghead"><h3>{{ single.name }}: log</h3><button class="ghost tiny" @click="startAdd">+ Add a day</button></div>
          <form v-if="edit" class="editrow" @submit.prevent="saveEdit">
            <b>{{ edit.isNew ? 'Add a day' : 'Edit ' + edit.day }}</b>
            <label v-if="edit.isNew">Date<input v-model="edit.day" type="date" :max="today" required /></label>
            <label>In<input v-model="edit.in" type="time" required /></label>
            <label>Out<input v-model="edit.out" type="time" /></label>
            <button class="tiny" type="submit">Save</button><button class="ghost tiny" type="button" @click="edit = null">Cancel</button>
            <span class="muted small">Saved as a manual entry. Leave Out empty if they have not left yet.</span>
          </form>
          <p v-if="editMsg" class="ok">{{ editMsg }}</p>
          <p v-if="!single.records.length" class="muted">No attendance in this range.</p>
          <div v-else class="summary-wrap"><table>
            <thead><tr><th>Date</th><th>In</th><th>Out</th><th>Hours</th><th>Source</th><th>PPE (required items)</th><th>Photo / video</th><th></th></tr></thead>
            <tbody>
              <tr v-for="r in single.records" :key="r.day">
                <td>{{ r.day }}</td>
                <td>{{ r.check_in.slice(11, 16) }}</td><td>{{ r.check_out ? r.check_out.slice(11, 16) : '–' }}</td>
                <td>{{ hm(r.worked_min) || '–' }}</td>
                <td>{{ sourceLabel(r.source) }}<span v-if="r.liveness === 'passed'" class="badge ok" title="Live video check passed">live</span><span v-else-if="r.liveness === 'no_turn'" class="badge warn" title="Video without a head turn: the face was recognised but the live check could not run. Open the video to check.">no turn</span></td>
                <td>{{ ppeText(r.ppe) }}</td>
                <td class="nowrap">
                  <button v-if="r.proof_in" class="ghost tiny" @click="showProof(single, r, 'in')">In</button>
                  <button v-if="r.proof_out" class="ghost tiny" @click="showProof(single, r, 'out')">Out</button>
                  <span v-if="!r.proof_in && !r.proof_out" class="muted">–</span>
                </td>
                <td class="nowrap">
                  <button class="ghost tiny" title="Edit check-in / check-out time" @click="startEdit(r)">Edit</button>
                  <button class="danger tiny" title="Delete this day" @click="removeDay(r)">Delete</button>
                </td>
              </tr>
            </tbody>
          </table></div>
        </div>
      </template>
    </div>
  </div>

  <div v-if="proof" class="modal" @click.self="proof = null">
    <div class="panel modal-box">
      <div class="modal-head"><b>{{ proof.title }}</b><button class="ghost tiny" @click="proof = null">Close</button></div>
      <AuthMedia :src="proof.url" :alt="proof.title" />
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
.gridtable td.leave { background: #1e3a8a; color: #bfdbfe; }
.legend { font-size: 12px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; }
.legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 3px; vertical-align: middle; }
.legend i.yes { background: #14532d; } .legend i.no { background: #3b1219; } .legend i.leave { background: #1e3a8a; }
.sub { display: block; font-size: 11px; }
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
.nowrap { white-space: nowrap; }
.loghead { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.editrow { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; margin: 8px 0 12px; padding: 10px; border: 1px solid var(--line); border-radius: 10px; }
.editrow label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--muted); }
.small { font-size: 12px; }
button.tiny { padding: 4px 10px; font-size: 12px; margin-right: 4px; }
.modal { position: fixed; inset: 0; background: rgba(0,0,0,.7); display: flex; align-items: center; justify-content: center; z-index: 100; padding: 16px; }
.modal-box { max-width: min(900px, 100%); width: auto; margin: 0; }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; }
@media (max-width: 640px) {
  .seg { display: flex; width: 100%; } .seg button { flex: 1; padding: 8px 4px; }
  .nav { width: 100%; justify-content: space-between; } .nav.dates input { flex: 1; }
  .csv { width: 100%; margin-left: 0; }
}
@media (max-width: 640px) { .panel .row > button { padding: 7px 10px; font-size: 13px; } }
</style>
