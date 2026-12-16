<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'

const st = ref(null)
const rows = ref([])
const busy = ref(false)
const error = ref('')
const saved = ref('')
let timer = null

const STATES = {
  stopped: ['Not running', 'bad'],
  starting: ['Starting…', 'info'],
  qr: ['Waiting for QR scan', 'info'],
  connected: ['Connected — bot is working', 'ok'],
  disconnected: ['Reconnecting…', 'info'],
  logged_out: ['Logged out from phone', 'bad'],
}
const label = computed(() => STATES[st.value?.state] || ['…', 'info'])

async function refresh() {
  try { st.value = await api.get('/api/whatsapp/status') } catch (e) { error.value = e.message }
}
async function act(path, confirmText) {
  if (confirmText && !confirm(confirmText)) return
  busy.value = true
  error.value = ''
  try { await api.json(path, {}); await refresh() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function loadRows() { rows.value = await api.get('/api/whatsapp/employees') }
async function savePhones() {
  error.value = ''; saved.value = ''
  try {
    const r = await api.put('/api/whatsapp/employees', rows.value.map((r) => ({
      person_id: r.person_id, phone: r.phone, remind_in: r.remind_in || '', remind_out: r.remind_out || '' })))
    saved.value = `Saved ${r.saved} authorized number${r.saved === 1 ? '' : 's'}`
    await refresh()
  } catch (e) { error.value = e.message }
}
// ---- bot settings: reminders, the watched group, keeping photos/videos
const cfg = ref(null)
const groupsText = ref('')
const cfgMsg = ref('')
const rounds = ref(['', '', '', ''])
async function loadCfg() {
  cfg.value = await api.get('/api/bot/settings')
  groupsText.value = (cfg.value.groups || []).join('\n')
  const t = cfg.value.reminder_times || []
  rounds.value = [0, 1, 2, 3].map((i) => t[i] || '')
}
async function saveCfg() {
  error.value = ''; cfgMsg.value = ''
  try {
    const times = rounds.value.filter(Boolean)
    if (!times.length) throw new Error('Set at least one check-in reminder time')
    cfg.value = await api.put('/api/bot/settings', { ...cfg.value, reminder_times: times,
      groups: groupsText.value.split('\n').map((g) => g.trim()).filter(Boolean) })
    loadCfg()
    cfgMsg.value = 'Bot settings saved. The bot picks them up within 2 minutes.'
  } catch (e) { error.value = e.message }
}

// ---- leave and login requests from WhatsApp, decided by HR
const req = ref({ leave: [], help: [] })
const reqMsg = ref('')
async function loadReq() { req.value = await api.get('/api/bot/requests') }
async function decide(kind, item, approve) {
  error.value = ''; reqMsg.value = ''
  try {
    await api.put(`/api/bot/requests/${kind}/${item.id}`, { approve })
    reqMsg.value = `${item.name}: ${approve ? 'approved' : 'rejected'}. The employee is told on WhatsApp.`
    await loadReq()
  } catch (e) { error.value = e.message }
}
const KIND = { login: 'Forgot login', problem: 'Attendance problem', app_checkin: 'Checked in on app' }
const fmtDay = (d) => new Date(d + 'T00:00').toLocaleDateString(undefined, { day: '2-digit', month: 'short' })
const pendingCount = computed(() => req.value.leave.filter((x) => x.status === 'pending').length
  + req.value.help.filter((x) => x.status === 'pending').length)

onMounted(() => {
  refresh(); loadRows().catch((e) => (error.value = e.message)); loadCfg().catch((e) => (error.value = e.message))
  loadReq().catch((e) => (error.value = e.message))
  timer = setInterval(refresh, 2000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="panel">
    <h2>WhatsApp attendance bot</h2>
    <p class="muted">
      Link a dedicated WhatsApp number. Employees then send a selfie to that number and their attendance
      is marked after their face is matched to their own profile.
    </p>

    <p v-if="st && !st.installed" class="err">
      The bot is not installed on this server. Follow <code>whatsapp_bot/README.md</code> (create the venv and install requirements).
    </p>
    <p v-else-if="st && !st.api_key_set" class="err">
      Set <code>DEVICE_API_KEY</code> in the server settings, then restart the backend.
    </p>

    <div v-if="st" class="wa-status">
      <span class="badge" :class="label[1]">{{ label[0] }}</span>
      <span v-if="st.mapped === 0" class="warn">No employee phone numbers set yet. Add them below, or every message is ignored.</span>
    </div>

    <div v-if="st?.state === 'qr' && st.qr" class="wa-qr">
      <img :src="'data:image/png;base64,' + st.qr" alt="WhatsApp QR code" />
      <ol>
        <li>On the bot phone open <b>WhatsApp</b>.</li>
        <li>Tap <b>Settings → Linked devices → Link a device</b>.</li>
        <li>Scan this code. It refreshes automatically.</li>
      </ol>
    </div>
    <p v-else-if="st?.state === 'logged_out'" class="warn">
      WhatsApp unlinked this device (it was removed from Linked devices on the phone, or the session expired).
      Click <b>Link WhatsApp</b> to scan a new QR code.
    </p>
    <p v-else-if="st?.state === 'connected'" class="ok">Linked and running. Attendance photos sent to this number are now processed.</p>

    <div class="wa-actions" v-if="st">
      <button v-if="!st.running" :disabled="busy || !st.installed || !st.api_key_set" @click="act('/api/whatsapp/start')">
        {{ st.linked ? 'Start bot' : 'Link WhatsApp (show QR)' }}
      </button>
      <button v-else class="ghost" :disabled="busy" @click="act('/api/whatsapp/stop')">Stop bot</button>
      <button v-if="st.linked || st.running" class="danger" :disabled="busy"
        @click="act('/api/whatsapp/reset', 'Unlink this WhatsApp account? You will need to scan a new QR code.')">
        Unlink account
      </button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
  </div>

  <div class="panel" style="margin-top: 16px">
    <h3>Authorized phone numbers</h3>
    <p class="muted">
      Only these numbers can mark attendance, and each can only mark its own employee. Use international format
      (e.g. +923001234567). Leave blank to block. Changes apply immediately, no restart needed.
    </p>
    <div class="wa-table">
      <table>
        <thead><tr><th>Employee</th><th>Code</th><th>WhatsApp number</th>
          <th title="Empty = company times, a time = their first round, or 'off'">Check-in reminders from</th><th title="Empty = company time, or 'off'">Check-out reminder</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.person_id">
            <td>{{ r.name }}</td>
            <td class="muted">{{ r.employee_code || '—' }}</td>
            <td><input v-model="r.phone" placeholder="+92…" inputmode="tel" /></td>
            <td><input v-model="r.remind_in" class="time" :placeholder="cfg ? cfg.reminder_times[0] : '08:00'" maxlength="5" /></td>
            <td><input v-model="r.remind_out" class="time" :placeholder="cfg ? cfg.check_out : '17:00'" maxlength="5" /></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="5" class="muted">Register people first.</td></tr>
        </tbody>
      </table>
    </div>
    <p class="muted small">Reminder times: leave empty for the company times below, type a time like <b>07:30</b> (their first
      check-in reminder; the company rounds after it still follow), or <b>off</b>.
      Employees can also set their own from the chat: <b>remind 07:30 17:00</b>, <b>remind off</b>.</p>
    <div class="wa-actions">
      <button :disabled="!rows.length" @click="savePhones">Save numbers and times</button>
      <span v-if="saved" class="ok">{{ saved }}</span>
    </div>
  </div>

  <div class="panel" style="margin-top: 16px">
    <h3>Requests from WhatsApp <span v-if="pendingCount" class="badge warn">{{ pendingCount }} waiting</span></h3>
    <p class="muted">Employees ask for these in the chat in their own words. Approve or reject: the bot tells the employee on
      WhatsApp. Approved leave days show as <b>leave</b> (not absent) in Attendance.</p>
    <h4>📝 Leave</h4>
    <div class="wa-table">
      <table>
        <thead><tr><th>Employee</th><th>Dates</th><th>Days</th><th>Type</th><th>Reason</th><th>Status</th><th></th></tr></thead>
        <tbody>
          <tr v-for="x in req.leave" :key="'l' + x.id">
            <td>{{ x.name }}</td>
            <td>{{ fmtDay(x.start) }}<template v-if="x.end !== x.start"> – {{ fmtDay(x.end) }}</template></td>
            <td>{{ x.days }}</td><td>{{ x.kind }}</td><td class="muted">{{ x.note || '—' }}</td>
            <td><span class="badge" :class="{ warn: x.status === 'pending' }">{{ x.status }}</span></td>
            <td class="nowrap"><template v-if="x.status === 'pending'">
              <button class="tiny" @click="decide('leave', x, true)">Approve</button>
              <button class="tiny ghost" @click="decide('leave', x, false)">Reject</button></template></td>
          </tr>
          <tr v-if="!req.leave.length"><td colspan="7" class="muted">No leave requests in the last 30 days.</td></tr>
        </tbody>
      </table>
    </div>
    <h4>🛠️ Login, attendance problems and app check-ins</h4>
    <div class="wa-table">
      <table>
        <thead><tr><th>Employee</th><th>What</th><th>When</th><th>Their message</th><th>Status</th><th></th></tr></thead>
        <tbody>
          <tr v-for="x in req.help" :key="'h' + x.id">
            <td>{{ x.name }}</td><td>{{ KIND[x.kind] || x.kind }}</td><td>{{ new Date(x.created_at).toLocaleString() }}</td>
            <td class="muted">{{ x.note || '—' }}</td>
            <td><span class="badge" :class="{ warn: x.status === 'pending' }">{{ x.status }}</span></td>
            <td class="nowrap"><template v-if="x.status === 'pending'">
              <button class="tiny" @click="decide('help', x, true)">{{ x.kind === 'problem' ? 'Resolved' : 'Approve' }}</button>
              <button class="tiny ghost" @click="decide('help', x, false)">{{ x.kind === 'problem' ? 'Close' : 'Reject' }}</button></template></td>
          </tr>
          <tr v-if="!req.help.length"><td colspan="6" class="muted">Nothing in the last 30 days.</td></tr>
        </tbody>
      </table>
    </div>
    <p class="muted small"><b>Forgotten login:</b> after approving, give the employee their login details yourself (the bot tells
      them HR will contact them). <b>Attendance problem:</b> one the bot could not fix (e.g. "shows absent"); mark it resolved or
      close it and the employee is told. <b>Checked in on app:</b> the employee told the bot they checked in on the app, so that
      day's reminders stopped. It is not a verified check-in here: compare with the app if needed.</p>
    <span v-if="reqMsg" class="ok">{{ reqMsg }}</span>
  </div>

  <div v-if="cfg" class="panel" style="margin-top: 16px">
    <h3>Reminders, group photos and stored photos</h3>
    <div class="cfg">
      <section>
        <h4>⏰ Reminders</h4>
        <label class="check"><input type="checkbox" v-model="cfg.reminders" /> Send missed check-in and check-out reminders on WhatsApp</label>
        <div class="grid">
          <label v-for="(t, i) in rounds" :key="i">Check-in check {{ i + 1 }}{{ i ? ' (optional)' : '' }}<input v-model="rounds[i]" type="time" /></label>
          <label>Check-out reminder at<input v-model="cfg.check_out" type="time" /></label>
          <label>Bot name (greetings and WhatsApp profile)<input v-model="cfg.bot_name" maxlength="25" /></label>
          <label>Attendance app name<input v-model="cfg.app_name" maxlength="40" /></label>
          <label>HR contact for people not on the list<input v-model="cfg.hr_contact" maxlength="120" placeholder="e.g. hr@company.com or +971 50 123 4567" /></label>
          <label>Send up to (minutes late)<input v-model.number="cfg.window_min" type="number" min="15" max="720" /></label>
          <label>Only people who wrote to the bot in the last (days)<input v-model.number="cfg.contact_days" type="number" min="0" max="365" /></label>
        </div>
        <p class="muted small">Employees check in on the attendance app first; WhatsApp is the backup when the app or phone has a
          problem. At each check-in time the bot checks attendance and reminds everyone whose check-in is still missing
          ("Please check in on {{ cfg.app_name }}", 3 or 4 times a day). If they reply that they checked in on the app, that day's
          reminders stop. The reminders stop as soon as a check-in is recorded, and nobody who asked for leave that day is
          reminded. A check-out reminder goes to people still checked in. To protect the number from a WhatsApp ban, the bot only
          writes first to employees who have written to it recently (0 = everyone, not recommended), and spaces the messages out.</p>
        <label class="check"><input type="checkbox" v-model="cfg.app_reminders" /> Also remind everyone {{ cfg.app_name }} lists as not checked in</label>
        <label>For the first (check-in checks)<input v-model.number="cfg.app_reminder_rounds" type="number" min="1" max="4" /></label>
        <p class="muted small">The bot reads {{ cfg.app_name }}'s list of people with no check-in today and sends each of them a
          reminder at the check-in times above (only the first ones you choose here). People it lists as present (checked in, not
          out) get only a check-out reminder at the check-out time. People on the bot's employee list get the
          normal reminders instead. These people never wrote to the bot, so each message raises the risk of a WhatsApp ban: keep
          the number of checks low.</p>
      </section>
      <section>
        <h4>👥 Attendance from a WhatsApp group</h4>
        <label class="check"><input type="checkbox" v-model="cfg.group_attendance" /> Record photos posted in these groups</label>
        <label class="block">Group names (one per line, exactly as in WhatsApp)<textarea v-model="groupsText" rows="3" /></label>
        <p class="muted small">The bot's WhatsApp number must be a member of the group. Everyone recognised in a photo posted there is
          checked in at the time the photo was posted (a later photo never checks them out). The bot posts <b>nothing</b> in the group:
          the result shows only here in the portal (source "WhatsApp group").</p>
      </section>
      <section>
        <h4>📷 Stored photos and videos</h4>
        <label class="check"><input type="checkbox" v-model="cfg.save_proofs" /> Keep the photo / video of each check-in and check-out</label>
        <label class="inline">Delete them after (days)<input v-model.number="cfg.keep_days" type="number" min="1" max="3650" /></label>
        <p class="muted small">Shown in Attendance (tick one person, then "In" / "Out" in their log). They show employees' faces,
          so keep them only as long as you need them.</p>
      </section>
    </div>
    <div class="wa-actions">
      <button @click="saveCfg">Save bot settings</button>
      <span v-if="cfgMsg" class="ok">{{ cfgMsg }}</span>
    </div>
  </div>
</template>

<style scoped>
.wa-status { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin: 14px 0; }
.wa-qr { display: flex; gap: 24px; align-items: center; flex-wrap: wrap; margin: 12px 0; }
.wa-qr img { width: 260px; height: 260px; background: #fff; padding: 10px; border-radius: 12px; image-rendering: pixelated; }
.wa-qr ol { margin: 0; padding-left: 20px; line-height: 1.9; }
.wa-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 14px; }
.wa-table { overflow-x: auto; }
.wa-table td { padding: 6px 8px; }
.wa-table input { width: 100%; min-width: 180px; }
code { background: #071a1c; padding: 1px 6px; border-radius: 6px; }
.wa-table input.time { min-width: 80px; width: 90px; }
.small { font-size: 13px; }
.cfg { display: grid; gap: 18px; }
.cfg h4 { margin: 0 0 8px; }
.cfg section { border-top: 1px solid var(--line); padding-top: 12px; }
.cfg .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 10px; margin: 8px 0; }
.cfg label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--muted); }
.cfg label.check { flex-direction: row; align-items: center; gap: 8px; color: var(--text); font-size: 14px; }
.cfg label.inline { max-width: 220px; }
.cfg textarea { background: #071a1c; color: var(--text); border: 1px solid var(--line); border-radius: 10px; padding: 9px 12px; font: inherit; resize: vertical; max-width: 420px; }
.nowrap { white-space: nowrap; }
button.tiny { padding: 4px 10px; font-size: 12px; margin-right: 4px; }
</style>
