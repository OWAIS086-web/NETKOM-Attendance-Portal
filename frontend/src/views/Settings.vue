<script setup>
import { ref, onMounted } from 'vue'
import { api, PROOFS } from '../api'

const TABS = [
  { key: 'general', label: 'General' }, { key: 'alerts', label: 'Email alerts' },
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
  const { proof, group_photos } = rules.value
  rules.value = await api.put('/api/settings/attendance', { proof, ppe_required: [], group_photos })
}, 'Saved. The WhatsApp bot uses them within 2 minutes.')
// ---------------------------------------------------------------- alerts
const alerts = ref(null)
const loadAlerts = async () => (alerts.value = await api.get('/api/alerts/status'))
const testAlert = () => guard(async () => {
  const r = await api.json('/api/alerts/test', {})
  note.value = `Test email sent to ${r.sent_to.join(', ')}.`
})

onMounted(() => guard(async () => {
  await loadRules()
}))
function open(t) {
  tab.value = t
  error.value = note.value = ''
  if (t === 'alerts') guard(loadAlerts)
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
      <p class="muted small">The same for everyone. A <b>video selfie</b> proves the person is really there (one person). A
        <b>photo</b> is quicker for field crews; with crew photos allowed, one photo of the team checks in everyone recognised in
        it by face. Safety gear is checked by HSE AI, not here.</p>
      <div class="form wide">
        <label>WhatsApp attendance proof<select v-model="rules.proof">
          <option v-for="(label, k) in PROOFS" :key="k" :value="k">{{ label }}</option></select></label>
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
