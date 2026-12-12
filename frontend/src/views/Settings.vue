<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api, WEEKDAYS, PPE_ITEMS, PROOFS } from '../api'
import AuthMedia from '../components/AuthMedia.vue'

const TABS = [
  { key: 'sites', label: 'Sites' }, { key: 'shifts', label: 'Shifts' }, { key: 'holidays', label: 'Holidays' },
  { key: 'leave', label: 'Leave' }, { key: 'assign', label: 'Assign people' }, { key: 'alerts', label: 'Email alerts' },
  { key: 'training', label: 'PPE training' },
]
const tab = ref('sites')
const error = ref('')
const note = ref('')
const sites = ref([])
const shifts = ref([])
const people = ref([])

async function guard(fn, ok = '') {
  error.value = note.value = ''
  try { await fn(); note.value = ok } catch (e) { error.value = e.message }
}
const loadSites = async () => (sites.value = await api.get('/api/sites'))
const loadShifts = async () => (shifts.value = await api.get('/api/shifts'))
const loadPeople = async () => (people.value = await api.get('/api/people'))
const shiftName = (id) => shifts.value.find((s) => s.id === id)?.name || '—'
const siteName = (id) => sites.value.find((s) => s.id === id)?.name || '—'

// ---------------------------------------------------------------- sites
const blankSite = () => ({ id: null, name: '', lat: '', lon: '', radius_m: 200, shift_id: null, proof: null, ppe_custom: false, ppe: [] })
const site = ref(blankSite())
const num = (v) => (v === '' || v === null || v === undefined ? null : Number(v))
function editSite(s) {
  site.value = { ...s, lat: s.lat ?? '', lon: s.lon ?? '', ppe_custom: s.ppe_required != null, ppe: [...(s.ppe_required || [])] }
}
const ppeLabel = (keys) => (keys.length ? PPE_ITEMS.filter((i) => keys.includes(i.key)).map((i) => i.label).join(', ') : 'No PPE check')
const siteProof = (s) => (s.proof ? PROOFS[s.proof] : `Default: ${PROOFS[rules.value?.proof] || ''}`)
const sitePpe = (s) => (s.ppe_required != null ? ppeLabel(s.ppe_required) : `Default: ${ppeLabel(rules.value?.ppe_required || [])}`)

// company-wide defaults (people without a site, and sites left on "default")
const rules = ref(null)
const loadRules = async () => (rules.value = await api.get('/api/settings/attendance'))
const saveRules = () => guard(async () => {
  const { proof, ppe_required, group_photos } = rules.value
  rules.value = await api.put('/api/settings/attendance', { proof, ppe_required, group_photos })
}, 'Defaults saved. The WhatsApp bot uses them within 2 minutes.')
function here() {
  if (!navigator.geolocation) return (error.value = 'This browser cannot share its location.')
  navigator.geolocation.getCurrentPosition(
    (p) => { site.value.lat = p.coords.latitude.toFixed(6); site.value.lon = p.coords.longitude.toFixed(6) },
    (e) => (error.value = 'Location not available: ' + e.message), { enableHighAccuracy: true, timeout: 15000 })
}
const saveSite = () => guard(async () => {
  const s = site.value
  const body = { name: s.name, lat: num(s.lat), lon: num(s.lon), radius_m: Number(s.radius_m), shift_id: s.shift_id || null,
    proof: s.proof || null, ppe_required: s.ppe_custom ? PPE_ITEMS.map((i) => i.key).filter((k) => s.ppe.includes(k)) : null }
  if (s.id) await api.put(`/api/sites/${s.id}`, body)
  else await api.json('/api/sites', body)
  site.value = blankSite()
  await loadSites()
}, 'Site saved.')
const delSite = (s) => confirm(`Delete site "${s.name}"? People assigned to it keep their records.`) &&
  guard(async () => { await api.del(`/api/sites/${s.id}`); await loadSites() }, 'Site deleted.')
const mapLink = (s) => `https://www.openstreetmap.org/?mlat=${s.lat}&mlon=${s.lon}#map=17/${s.lat}/${s.lon}`

// ---------------------------------------------------------------- shifts
const blankShift = () => ({ id: null, name: '', start: '08:00', end: '17:00', grace_min: 10, overtime_after_min: 30, workdays: '012345', is_default: false })
const shift = ref(blankShift())
function toggleDay(d) {
  const s = new Set(shift.value.workdays.split(''))
  s.has(String(d)) ? s.delete(String(d)) : s.add(String(d))
  shift.value.workdays = [...s].sort().join('')
}
const saveShift = () => guard(async () => {
  const { id, ...body } = shift.value
  body.grace_min = Number(body.grace_min)
  body.overtime_after_min = Number(body.overtime_after_min)
  if (id) await api.put(`/api/shifts/${id}`, body)
  else await api.json('/api/shifts', body)
  shift.value = blankShift()
  await loadShifts()
}, 'Shift saved.')
const delShift = (s) => confirm(`Delete shift "${s.name}"?`) &&
  guard(async () => { await api.del(`/api/shifts/${s.id}`); await loadShifts() }, 'Shift deleted.')
const days = (w) => w.split('').map((d) => WEEKDAYS[d]).join(', ') || 'none'

// ---------------------------------------------------------------- holidays
const year = ref(new Date().getFullYear())
const holidays = ref([])
const holiday = ref({ day: '', name: '' })
const loadHolidays = async () => (holidays.value = await api.get(`/api/holidays?year=${year.value}`))
const addHoliday = () => guard(async () => {
  await api.json('/api/holidays', holiday.value)
  holiday.value = { day: '', name: '' }
  await loadHolidays()
}, 'Holiday added.')
const delHoliday = (h) => guard(async () => { await api.del(`/api/holidays/${h.id}`); await loadHolidays() })

// ---------------------------------------------------------------- leave
const KINDS = ['annual', 'sick', 'casual', 'unpaid', 'other']
const leaves = ref([])
const leave = ref({ person_id: '', start: '', end: '', kind: 'annual', note: '' })
const loadLeaves = async () => (leaves.value = await api.get('/api/leaves'))
const addLeave = () => guard(async () => {
  const l = leave.value
  await api.json('/api/leaves', { ...l, person_id: Number(l.person_id), end: l.end || l.start, note: l.note || null })
  leave.value = { person_id: '', start: '', end: '', kind: 'annual', note: '' }
  await loadLeaves()
}, 'Leave saved.')
const delLeave = (l) => guard(async () => { await api.del(`/api/leaves/${l.id}`); await loadLeaves() })
const decide = (l, approve) => guard(async () => {
  await api.put(`/api/leaves/${l.id}/decision`, { approve })
  await loadLeaves()
}, approve ? 'Leave approved. The employee is told on WhatsApp.' : 'Leave rejected. The employee is told on WhatsApp.')
const pendingLeaves = computed(() => leaves.value.filter((l) => l.status === 'pending'))

// ---------------------------------------------------------------- assign people
const picked = ref([])
const search = ref('')
const assignSite = ref('')
const assignShift = ref('')
const filtered = computed(() => people.value.filter((p) =>
  (p.name + ' ' + (p.employee_code || '')).toLowerCase().includes(search.value.toLowerCase())))
const allPicked = computed(() => filtered.value.length && filtered.value.every((p) => picked.value.includes(p.id)))
function pickAll() { picked.value = allPicked.value ? [] : filtered.value.map((p) => p.id) }
const assign = (what) => guard(async () => {
  const body = { person_ids: picked.value, set_site: what === 'site', set_shift: what === 'shift',
    site_id: assignSite.value === '' ? null : Number(assignSite.value), shift_id: assignShift.value === '' ? null : Number(assignShift.value) }
  const r = await api.json('/api/people/assign', body)
  await loadPeople()
  note.value = `Updated ${r.updated} ${r.updated === 1 ? 'person' : 'people'}.`
})

// ---------------------------------------------------------------- alerts
const alerts = ref(null)
const loadAlerts = async () => (alerts.value = await api.get('/api/alerts/status'))
const testAlert = () => guard(async () => {
  const r = await api.json('/api/alerts/test', {})
  note.value = `Test email sent to ${r.sent_to.join(', ')}.`
})

// ---------------------------------------------------------------- PPE training
const training = ref(null)
let poll = null
const loadTraining = async () => {
  training.value = await api.get('/api/training/status')
  clearTimeout(poll)
  if (training.value.training) poll = setTimeout(loadTraining, 3000)
}
const train = () => guard(async () => { await api.json('/api/training/train', {}); await loadTraining() }, 'Training started. This can take a few minutes.')
const wipe = () => confirm('Delete all saved training photos and learned checks? The built-in rules will be used again.') &&
  guard(async () => { await api.del('/api/training/data'); await Promise.all([loadTraining(), loadPhotos()]) }, 'Training data deleted.')
const pctText = (v) => (v == null ? '—' : Math.round(v * 100) + '%')
const photos = ref([])
const photoLimit = ref(24)
const bigPhoto = ref('')
const loadPhotos = async () => (photos.value = await api.get('/api/training/photos'))
const delPhoto = (p) => confirm('Delete this training photo and its answers?') && guard(async () => {
  await api.del(`/api/training/photos/${p.image}`)
  photos.value = photos.value.filter((x) => x.image !== p.image)
  await loadTraining()
}, 'Photo deleted. Press Train now to update the learned checks.')
const answers = (p) => p.people.map((c, i) => `Person ${i + 1}: ` + PPE_ITEMS.filter((it) => it.key in c)
  .map((it) => `${c[it.key] ? '✔' : '✘'} ${it.label}`).join(', ')).join('\n')
onBeforeUnmount(() => clearTimeout(poll))

onMounted(() => guard(async () => {
  await Promise.all([loadSites(), loadShifts(), loadPeople(), loadHolidays(), loadLeaves(), loadRules()])
}))
function open(t) {
  tab.value = t
  error.value = note.value = ''
  if (t === 'alerts') guard(loadAlerts)
  if (t === 'training') guard(async () => { await Promise.all([loadTraining(), loadPhotos()]) })
}
</script>

<template>
  <div class="panel">
    <h2>Sites, shifts &amp; settings</h2>
    <div class="tabs">
      <button v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" @click="open(t.key)">{{ t.label }}</button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="note" class="ok">{{ note }}</p>
  </div>

  <!-- SITES -->
  <template v-if="tab === 'sites'">
    <div v-if="rules" class="panel">
      <h3>Company defaults</h3>
      <p class="muted small">Used for people without a site, and for sites left on “default”. A <b>video selfie</b> with head turns
        proves the person is really there (best for the office: no PPE, one person). A <b>photo</b> is quicker for field crews and
        is checked for PPE; with crew photos allowed, one photo of the team checks in everyone recognised in it.</p>
      <div class="form wide">
        <label>WhatsApp attendance proof<select v-model="rules.proof">
          <option v-for="(label, k) in PROOFS" :key="k" :value="k">{{ label }}</option></select></label>
      </div>
      <div class="row days"><span class="muted">Required PPE:</span>
        <label v-for="it in PPE_ITEMS" :key="it.key" class="day" :class="{ on: rules.ppe_required.includes(it.key) }">
          <input v-model="rules.ppe_required" type="checkbox" :value="it.key" />{{ it.label }}</label>
      </div>
      <label class="check"><input v-model="rules.group_photos" type="checkbox" /> Allow crew photos: one WhatsApp photo checks in
        everyone recognised in it (people whose site needs a video are still refused)</label>
      <button @click="saveRules">Save defaults</button>
    </div>
    <div class="panel">
      <h3>{{ site.id ? 'Edit site' : 'Add a site' }}</h3>
      <p class="muted small">With a location and radius, WhatsApp attendance for people at this site only counts when they share a
        location inside the circle. Leave the location empty for an office without that check.</p>
      <div class="form">
        <label>Name<input v-model="site.name" placeholder="e.g. Tower A" maxlength="100" /></label>
        <label>Latitude<input v-model="site.lat" placeholder="24.860700" inputmode="decimal" /></label>
        <label>Longitude<input v-model="site.lon" placeholder="67.001100" inputmode="decimal" /></label>
        <label>Radius (m)<input v-model="site.radius_m" type="number" min="20" max="20000" /></label>
        <label>Default shift<select v-model="site.shift_id"><option :value="null">None</option>
          <option v-for="s in shifts" :key="s.id" :value="s.id">{{ s.name }}</option></select></label>
        <label class="span2">WhatsApp proof<select v-model="site.proof"><option :value="null">Company default</option>
          <option v-for="(label, k) in PROOFS" :key="k" :value="k">{{ label }}</option></select></label>
      </div>
      <label class="check"><input v-model="site.ppe_custom" type="checkbox" /> Own PPE rule for this site (otherwise the company default)</label>
      <div v-if="site.ppe_custom" class="row days"><span class="muted">Required PPE (none = office, no PPE check):</span>
        <label v-for="it in PPE_ITEMS" :key="it.key" class="day" :class="{ on: site.ppe.includes(it.key) }">
          <input v-model="site.ppe" type="checkbox" :value="it.key" />{{ it.label }}</label>
      </div>
      <div class="row">
        <button class="ghost" type="button" @click="here">Use my current location</button>
        <button :disabled="!site.name.trim()" @click="saveSite">{{ site.id ? 'Save changes' : 'Add site' }}</button>
        <button v-if="site.id" class="ghost" @click="site = blankSite()">Cancel</button>
      </div>
    </div>
    <div class="panel scroll">
      <h3>Sites</h3>
      <p v-if="!sites.length" class="muted">No sites yet.</p>
      <table v-else>
        <thead><tr><th>Name</th><th>Area</th><th>Default shift</th><th>WhatsApp proof</th><th>Required PPE</th><th></th></tr></thead>
        <tbody><tr v-for="s in sites" :key="s.id">
          <td>{{ s.name }}</td>
          <td><template v-if="s.lat != null && s.lon != null"><a :href="mapLink(s)" target="_blank" rel="noopener">{{ s.lat.toFixed(5) }}, {{ s.lon.toFixed(5) }}</a> · {{ s.radius_m }} m</template>
            <span v-else class="muted">No location check</span></td>
          <td>{{ shiftName(s.shift_id) }}</td>
          <td :class="{ muted: !s.proof }">{{ siteProof(s) }}</td>
          <td :class="{ muted: s.ppe_required == null }">{{ sitePpe(s) }}</td>
          <td class="actions"><button class="ghost" @click="editSite(s)">Edit</button><button class="danger" @click="delSite(s)">Delete</button></td>
        </tr></tbody>
      </table>
    </div>
  </template>

  <!-- SHIFTS -->
  <template v-if="tab === 'shifts'">
    <div class="panel">
      <h3>{{ shift.id ? 'Edit shift' : 'Add a shift' }}</h3>
      <p class="muted small">Late = check-in after start + grace minutes. Overtime = time worked beyond the shift, counted when it is at
        least the overtime threshold. An end before the start is a night shift (it ends the next morning).</p>
      <div class="form">
        <label>Name<input v-model="shift.name" placeholder="e.g. Day shift" maxlength="60" /></label>
        <label>Start<input v-model="shift.start" type="time" /></label>
        <label>End<input v-model="shift.end" type="time" /></label>
        <label>Grace (min)<input v-model="shift.grace_min" type="number" min="0" max="240" /></label>
        <label>Overtime after (min)<input v-model="shift.overtime_after_min" type="number" min="0" max="600" /></label>
      </div>
      <div class="row days">
        <span class="muted">Working days:</span>
        <label v-for="(d, i) in WEEKDAYS" :key="d" class="day" :class="{ on: shift.workdays.includes(String(i)) }">
          <input type="checkbox" :checked="shift.workdays.includes(String(i))" @change="toggleDay(i)" />{{ d }}</label>
      </div>
      <label class="check"><input v-model="shift.is_default" type="checkbox" /> Default shift for people with no shift and no site shift</label>
      <div class="row">
        <button :disabled="!shift.name.trim()" @click="saveShift">{{ shift.id ? 'Save changes' : 'Add shift' }}</button>
        <button v-if="shift.id" class="ghost" @click="shift = blankShift()">Cancel</button>
      </div>
    </div>
    <div class="panel scroll">
      <h3>Shifts</h3>
      <p v-if="!shifts.length" class="muted">No shifts yet. Without a shift, hours are counted but nobody is late and there is no overtime.</p>
      <table v-else>
        <thead><tr><th>Name</th><th>Hours</th><th>Grace</th><th>Overtime after</th><th>Days</th><th></th></tr></thead>
        <tbody><tr v-for="s in shifts" :key="s.id">
          <td>{{ s.name }} <span v-if="s.is_default" class="badge info">default</span></td>
          <td>{{ s.start }}–{{ s.end }}<span v-if="s.end <= s.start" class="muted"> (night)</span></td>
          <td>{{ s.grace_min }} min</td><td>{{ s.overtime_after_min }} min</td><td>{{ days(s.workdays) }}</td>
          <td class="actions"><button class="ghost" @click="shift = { ...s }">Edit</button><button class="danger" @click="delShift(s)">Delete</button></td>
        </tr></tbody>
      </table>
    </div>
  </template>

  <!-- HOLIDAYS -->
  <template v-if="tab === 'holidays'">
    <div class="panel">
      <h3>Add a holiday</h3>
      <div class="row">
        <input v-model="holiday.day" type="date" aria-label="Date" />
        <input v-model="holiday.name" placeholder="e.g. Eid ul-Fitr" maxlength="100" style="flex: 1" />
        <button :disabled="!holiday.day || !holiday.name.trim()" @click="addHoliday">Add</button>
      </div>
    </div>
    <div class="panel scroll">
      <div class="row" style="justify-content: space-between">
        <h3>Holidays in {{ year }}</h3>
        <div class="row"><button class="ghost" @click="year--; guard(loadHolidays)">◀</button><button class="ghost" @click="year++; guard(loadHolidays)">▶</button></div>
      </div>
      <p v-if="!holidays.length" class="muted">None.</p>
      <table v-else><tbody><tr v-for="h in holidays" :key="h.id">
        <td>{{ h.day }}</td><td>{{ h.name }}</td><td class="actions"><button class="danger" @click="delHoliday(h)">Delete</button></td>
      </tr></tbody></table>
    </div>
  </template>

  <!-- LEAVE -->
  <template v-if="tab === 'leave'">
    <div class="panel">
      <h3>Add leave</h3>
      <div class="form">
        <label>Person<select v-model="leave.person_id"><option value="" disabled>Choose…</option>
          <option v-for="p in people" :key="p.id" :value="p.id">{{ p.name }}{{ p.employee_code ? ' · ' + p.employee_code : '' }}</option></select></label>
        <label>From<input v-model="leave.start" type="date" /></label>
        <label>To<input v-model="leave.end" type="date" :min="leave.start" /></label>
        <label>Type<select v-model="leave.kind"><option v-for="k in KINDS" :key="k" :value="k">{{ k }}</option></select></label>
        <label>Note<input v-model="leave.note" maxlength="200" /></label>
      </div>
      <button :disabled="!leave.person_id || !leave.start" @click="addLeave">Save leave</button>
    </div>
    <div v-if="pendingLeaves.length" class="panel scroll">
      <h3>Leave requests from WhatsApp <span class="badge info">{{ pendingLeaves.length }}</span></h3>
      <table>
        <thead><tr><th>Name</th><th>From</th><th>To</th><th>Days</th><th>Type</th><th>Note</th><th></th></tr></thead>
        <tbody><tr v-for="l in pendingLeaves" :key="l.id">
          <td>{{ l.name }}</td><td>{{ l.start }}</td><td>{{ l.end }}</td><td>{{ l.days }}</td><td>{{ l.kind }}</td><td>{{ l.note }}</td>
          <td class="actions"><button @click="decide(l, true)">Approve</button><button class="danger" @click="decide(l, false)">Reject</button></td>
        </tr></tbody>
      </table>
    </div>
    <div class="panel scroll">
      <h3>Leave</h3>
      <p v-if="!leaves.length" class="muted">No leave recorded.</p>
      <table v-else>
        <thead><tr><th>Name</th><th>From</th><th>To</th><th>Days</th><th>Type</th><th>Note</th><th>Status</th><th></th></tr></thead>
        <tbody><tr v-for="l in leaves" :key="l.id">
          <td>{{ l.name }}</td><td>{{ l.start }}</td><td>{{ l.end }}</td><td>{{ l.days }}</td><td>{{ l.kind }}</td><td>{{ l.note }}</td>
          <td><span class="badge" :class="{ ok: l.status === 'approved', bad: l.status === 'rejected', info: l.status === 'pending' }">{{ l.status }}</span>
            <small v-if="l.source === 'whatsapp'" class="muted"> WhatsApp</small></td>
          <td class="actions"><button class="danger" @click="delLeave(l)">Delete</button></td>
        </tr></tbody>
      </table>
    </div>
  </template>

  <!-- ASSIGN -->
  <template v-if="tab === 'assign'">
    <div class="panel">
      <h3>Assign site and shift</h3>
      <p class="muted small">Tick people, then set their site or shift. A person's own shift wins over their site's shift.</p>
      <div class="row">
        <select v-model="assignSite"><option value="">No site</option><option v-for="s in sites" :key="s.id" :value="s.id">{{ s.name }}</option></select>
        <button :disabled="!picked.length" @click="assign('site')">Set site ({{ picked.length }})</button>
        <select v-model="assignShift"><option value="">Site's shift / default</option><option v-for="s in shifts" :key="s.id" :value="s.id">{{ s.name }}</option></select>
        <button :disabled="!picked.length" @click="assign('shift')">Set shift ({{ picked.length }})</button>
      </div>
    </div>
    <div class="panel scroll">
      <input v-model="search" placeholder="Search name or code…" style="width: 100%; margin-bottom: 10px" />
      <table>
        <thead><tr><th><input type="checkbox" :checked="allPicked" aria-label="Select all" @change="pickAll" /></th><th>Name</th><th>Code</th><th>Site</th><th>Shift</th></tr></thead>
        <tbody><tr v-for="p in filtered" :key="p.id">
          <td><input v-model="picked" type="checkbox" :value="p.id" :aria-label="p.name" /></td>
          <td>{{ p.name }}</td><td>{{ p.employee_code }}</td><td>{{ siteName(p.site_id) }}</td><td>{{ p.shift_id ? shiftName(p.shift_id) : '—' }}</td>
        </tr></tbody>
      </table>
    </div>
  </template>

  <!-- ALERTS -->
  <div v-if="tab === 'alerts'" class="panel">
    <h3>Email alerts</h3>
    <p class="muted small">The server emails you when the WhatsApp bot stops (it also restarts it), when WhatsApp is unlinked or
      disconnected, and when disk space is low. Set it up on the server with SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
      SMTP_FROM and ALERT_EMAILS.</p>
    <template v-if="alerts">
      <p>Email: <b :class="alerts.email_configured ? 'ok' : 'warn'">{{ alerts.email_configured ? 'set up' : 'not set up' }}</b>
        <span v-if="alerts.recipients.length" class="muted"> · to {{ alerts.recipients.join(', ') }}</span></p>
      <p>Disk: {{ alerts.disk.free_gb }} GB free ({{ alerts.disk.free_pct }}%)</p>
      <p v-if="!alerts.problems.length" class="ok">No problems right now.</p>
      <p v-for="p in alerts.problems" :key="p.condition" class="err">⚠ {{ p.title }}: {{ p.detail }}</p>
      <div class="row"><button :disabled="!alerts.email_configured" @click="testAlert">Send test email</button>
        <button class="ghost" @click="guard(loadAlerts)">Refresh</button></div>
    </template>
  </div>

  <!-- TRAINING -->
  <div v-if="tab === 'training'" class="panel">
    <h3>Teach the PPE checks with your own site photos</h3>
    <p class="muted small">On <router-link to="/detect">Detect &amp; mark</router-link>, analyse a site photo, fix any wrong PPE
      answer and press <b>Save correction</b>. After about {{ training?.min_examples || 30 }} corrected people per item (with both
      “yes” and “no” examples), press Train. A learned check is only switched on if it beats the built-in rule on photos it did not
      learn from.</p>
    <template v-if="training">
      <p>{{ training.photos }} photos saved.</p>
      <table>
        <thead><tr><th>Item</th><th>Yes</th><th>No</th><th>Learned</th><th>Rule</th><th>Status</th></tr></thead>
        <tbody><tr v-for="it in PPE_ITEMS" :key="it.key">
          <td>{{ it.label }}</td><td>{{ training.counts[it.key].yes }}</td><td>{{ training.counts[it.key].no }}</td>
          <td>{{ pctText(training.report?.items[it.key]?.learned_accuracy) }}</td>
          <td>{{ pctText(training.report?.items[it.key]?.rule_accuracy) }}</td>
          <td><span v-if="training.report?.items[it.key]?.active" class="badge ok">learned check on</span>
            <span v-else class="muted small">{{ training.report?.items[it.key]?.note || 'not trained' }}</span></td>
        </tr></tbody>
      </table>
      <p v-if="training.report" class="muted small">Last trained {{ training.report.trained_at.replace('T', ' ') }}.</p>
      <p v-if="training.error" class="err">Training failed: {{ training.error }}</p>
      <div class="row">
        <button :disabled="training.training || !training.photos" @click="train">{{ training.training ? 'Training…' : 'Train now' }}</button>
        <button class="danger" :disabled="training.training || !training.photos" @click="wipe">Delete all training photos</button>
        <router-link to="/detect"><button class="ghost">+ Add a site photo</button></router-link>
      </div>
      <h4 v-if="photos.length" style="margin-top: 18px">Saved photos ({{ photos.length }})</h4>
      <div class="gallery">
        <figure v-for="p in photos.slice(0, photoLimit)" :key="p.image" :title="answers(p)">
          <div class="thumb" @click="bigPhoto = p.image"><AuthMedia :src="`/api/training/photos/${p.image}`" :alt="answers(p)" /></div>
          <figcaption>
            <span class="muted small">{{ (p.at || '').replace('T', ' ').slice(0, 16) }} · {{ p.people.length }} {{ p.people.length === 1 ? 'person' : 'people' }}</span>
            <button class="danger tiny" @click="delPhoto(p)">Delete</button>
          </figcaption>
        </figure>
      </div>
      <button v-if="photos.length > photoLimit" class="ghost" @click="photoLimit += 24">Show more</button>
    </template>
  </div>
  <div v-if="bigPhoto" class="modal" @click.self="bigPhoto = ''">
    <div class="panel modal-box">
      <div class="modal-head"><b>Training photo</b><button class="ghost tiny" @click="bigPhoto = ''">Close</button></div>
      <AuthMedia :src="`/api/training/photos/${bigPhoto}`" />
      <pre class="muted small">{{ answers(photos.find((p) => p.image === bigPhoto) || { people: [] }) }}</pre>
    </div>
  </div>
</template>

<style scoped>
.tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.tabs button { background: transparent; color: var(--muted); border: 1px solid var(--line); padding: 7px 14px; }
.tabs button.on { background: linear-gradient(180deg, #5eead4, #14b8a6); color: #042f2e; border-color: transparent; }
.form { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; margin-bottom: 12px; }
.form label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--muted); }
.form input, .form select { width: 100%; }
.form.wide { grid-template-columns: minmax(260px, 340px); }
.form .span2 { grid-column: span 2; }
@media (max-width: 640px) { .form .span2 { grid-column: auto; } }
.small { font-size: 13px; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); font-size: 14px; }
td.actions { white-space: nowrap; text-align: right; }
td.actions button { padding: 5px 10px; margin-left: 6px; }
.days { margin: 4px 0 10px; }
.day { display: inline-flex; align-items: center; gap: 4px; padding: 5px 10px; border: 1px solid var(--line); border-radius: 999px; cursor: pointer; font-size: 13px; }
.day input { display: none; }
.day.on { background: rgba(45,212,191,.18); border-color: var(--acc); color: #5eead4; }
.check { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; font-size: 14px; }
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 12px; margin: 10px 0; }
.gallery figure { margin: 0; border: 1px solid var(--line); border-radius: 12px; overflow: hidden; background: #071a1c; }
.gallery .thumb { height: 130px; overflow: hidden; cursor: zoom-in; display: flex; align-items: center; justify-content: center; }
.gallery .thumb :deep(img) { width: 100%; height: 130px; object-fit: cover; border-radius: 0; }
.gallery figcaption { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 6px 8px; }
button.tiny { padding: 4px 10px; font-size: 12px; }
.modal { position: fixed; inset: 0; background: rgba(0,0,0,.7); display: flex; align-items: center; justify-content: center; z-index: 100; padding: 16px; }
.modal-box { max-width: min(900px, 100%); margin: 0; }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; }
pre { white-space: pre-wrap; }
</style>
