<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { api, PPE_ITEMS, PROOFS } from '../api'
import { ask } from '../dialog'
import AuthMedia from '../components/AuthMedia.vue'

const TABS = [
  { key: 'general', label: 'General' }, { key: 'alerts', label: 'Email alerts' }, { key: 'training', label: 'PPE training' },
]
const tab = ref('general')
const error = ref('')
const note = ref('')

async function guard(fn, ok = '') {
  error.value = note.value = ''
  try { await fn(); note.value = ok } catch (e) { error.value = e.message }
}

// company-wide attendance rules (the same for everyone)
const rules = ref(null)
const loadRules = async () => (rules.value = await api.get('/api/settings/attendance'))
const saveRules = () => guard(async () => {
  const { proof, ppe_required, group_photos } = rules.value
  rules.value = await api.put('/api/settings/attendance', { proof, ppe_required, group_photos })
}, 'Saved. The WhatsApp bot uses them within 2 minutes.')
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
const wipe = async () => (await ask({ title: 'Delete all training data?', message: 'All saved training photos and learned checks are deleted.',
  details: ['The built-in rules are used again.'], ok: 'Delete all', danger: true })) &&
  guard(async () => { await api.del('/api/training/data'); await Promise.all([loadTraining(), loadPhotos()]) }, 'Training data deleted.')
const pctText = (v) => (v == null ? '—' : Math.round(v * 100) + '%')
const photos = ref([])
const photoLimit = ref(24)
const bigPhoto = ref('')
const loadPhotos = async () => (photos.value = await api.get('/api/training/photos'))
const delPhoto = async (p) => (await ask({ title: 'Delete this training photo?', message: 'The photo and its answers are deleted.',
  ok: 'Delete photo', danger: true })) && guard(async () => {
  await api.del(`/api/training/photos/${p.image}`)
  photos.value = photos.value.filter((x) => x.image !== p.image)
  await loadTraining()
}, 'Photo deleted. Press Train now to update the learned checks.')
const answers = (p) => p.people.map((c, i) => `Person ${i + 1}: ` + PPE_ITEMS.filter((it) => it.key in c)
  .map((it) => `${c[it.key] ? '✔' : '✘'} ${it.label}`).join(', ')).join('\n')
onBeforeUnmount(() => clearTimeout(poll))

onMounted(() => guard(async () => {
  await loadRules()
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
    <h2>Settings</h2>
    <div class="tabs">
      <button v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" @click="open(t.key)">{{ t.label }}</button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="note" class="ok">{{ note }}</p>
  </div>

  <!-- GENERAL -->
  <template v-if="tab === 'general'">
    <div v-if="rules" class="panel">
      <h3>Attendance rules</h3>
      <p class="muted small">The same for everyone. A <b>video selfie</b> proves the person is really there (one person, no PPE
        check needed). A <b>photo</b> is quicker for field crews and is checked for PPE; with crew photos allowed, one photo of
        the team checks in everyone recognised in it.</p>
      <div class="form wide">
        <label>WhatsApp attendance proof<select v-model="rules.proof">
          <option v-for="(label, k) in PROOFS" :key="k" :value="k">{{ label }}</option></select></label>
      </div>
      <div class="row days"><span class="muted">Required PPE:</span>
        <label v-for="it in PPE_ITEMS" :key="it.key" class="day" :class="{ on: rules.ppe_required.includes(it.key) }">
          <input v-model="rules.ppe_required" type="checkbox" :value="it.key" />{{ it.label }}</label>
      </div>
      <label class="check"><input v-model="rules.group_photos" type="checkbox" /> Allow crew photos: one WhatsApp photo checks in
        everyone recognised in it</label>
      <button @click="saveRules">Save</button>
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
    <h3>Teach the PPE checks with your own work photos</h3>
    <p class="muted small">On <router-link to="/detect">Detect &amp; mark</router-link>, analyse a work photo, fix any wrong PPE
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
        <router-link to="/detect"><button class="ghost">+ Add a work photo</button></router-link>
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
