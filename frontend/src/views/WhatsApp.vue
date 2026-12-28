<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { ask } from '../dialog'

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
  if (confirmText && !(await ask(confirmText))) return
  busy.value = true
  error.value = ''
  try { await api.json(path, {}); await refresh() } catch (e) { error.value = e.message } finally { busy.value = false }
}
// The bot's ON/OFF switch: OFF stops it and keeps it off, even after the server restarts
async function setPower(on) {
  if (!on && !(await ask({ title: 'Turn the bot OFF?', message: 'The bot stops answering WhatsApp messages and sends no reminders.',
    details: ['It stays off, also after the server restarts, until you turn it ON again.', 'WhatsApp stays linked: no new QR code is needed.'],
    ok: 'Turn OFF', danger: true }))) return
  busy.value = true; error.value = ''
  try { await api.put('/api/whatsapp/enabled', { enabled: on }); await refresh() }
  catch (e) { error.value = e.message } finally { busy.value = false }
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
// Remove a number: that employee can no longer use the bot (their reminder times are cleared too)
async function removePhone(r) {
  if (!(await ask({ title: `Remove ${r.name}'s number?`, message: 'They can no longer mark attendance or get reminders on WhatsApp.',
    details: ['Add a number again at any time.'], ok: 'Remove number', danger: true, undo: true }))) return
  r.phone = ''; r.remind_in = ''; r.remind_out = ''
  await savePhones()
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
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']     // index = work_days value (Monday = 0)
function toggleDay(i) {
  const d = new Set(cfg.value.work_days || [0, 1, 2, 3, 4, 5])
  if (d.has(i)) { if (d.size > 1) d.delete(i) } else d.add(i)
  cfg.value.work_days = [...d].sort()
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

onMounted(() => {
  refresh(); loadRows().catch((e) => (error.value = e.message)); loadCfg().catch((e) => (error.value = e.message))
  timer = setInterval(refresh, 2000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="panel">
    <div class="cfg-head">
      <h2>WhatsApp attendance bot</h2>
      <div v-if="st" class="power" :class="st.enabled ? 'on' : 'off'">
        <span>Bot is <b>{{ st.enabled ? 'ON' : 'OFF' }}</b></span>
        <button class="switch" role="switch" :aria-checked="st.enabled" :disabled="busy"
          :title="st.enabled ? 'Turn the bot off' : 'Turn the bot on'" @click="setPower(!st.enabled)">
          <span class="knob"></span>
        </button>
      </div>
    </div>
    <p v-if="st && !st.enabled" class="warn">
      The bot is turned <b>OFF</b>: it does not answer messages or send reminders, and it stays off after a server
      restart. Turn it ON with the switch above.
    </p>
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
      <button v-if="!st.running" :disabled="busy || !st.enabled || !st.installed || !st.api_key_set" @click="act('/api/whatsapp/start')">
        {{ st.linked ? 'Start bot' : 'Link WhatsApp (show QR)' }}
      </button>
      <button v-else class="ghost" :disabled="busy" @click="act('/api/whatsapp/stop')">Stop bot</button>
      <button v-if="st.linked || st.running" class="danger" :disabled="busy"
        @click="act('/api/whatsapp/reset', { title: 'Unlink this WhatsApp account?', message: 'The bot stops and is signed out of WhatsApp.', details: ['To use it again, scan a new QR code with the bot phone.'], ok: 'Unlink', danger: true, undo: true })">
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
          <th title="Empty = company times, a time = their first round, or 'off'">Check-in reminders from</th><th title="Empty = company time, or 'off'">Check-out reminder</th><th></th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.person_id">
            <td>{{ r.name }}</td>
            <td class="muted">{{ r.employee_code || '—' }}</td>
            <td><input v-model="r.phone" placeholder="+92…" inputmode="tel" /></td>
            <td><input v-model="r.remind_in" class="time" :placeholder="cfg ? cfg.reminder_times[0] : '08:00'" maxlength="5" /></td>
            <td><input v-model="r.remind_out" class="time" :placeholder="cfg ? cfg.check_out : '17:00'" maxlength="5" /></td>
            <td><button v-if="r.phone" class="danger tiny" title="Remove this number" @click="removePhone(r)">Remove</button></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="6" class="muted">Register people first.</td></tr>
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

  <div v-if="cfg" class="panel" style="margin-top: 16px">
    <div class="cfg-head">
      <div>
        <h3>Bot settings</h3>
        <p class="muted small">Reminders, group photos and stored photos. The bot picks up changes within 2 minutes.</p>
      </div>
      <button @click="saveCfg">Save bot settings</button>
    </div>

    <div class="cards">
      <!-- the bot itself -->
      <section class="card">
        <header><span class="ico">🤖</span><div><h4>Bot</h4><small>Name and contact shown in chats</small></div></header>
        <label>Bot name <small>greetings and WhatsApp profile</small><input v-model="cfg.bot_name" maxlength="25" /></label>
        <label>Attendance app name<input v-model="cfg.app_name" maxlength="40" /></label>
        <label>HR contact <small>for people not on the list</small><input v-model="cfg.hr_contact" maxlength="120" placeholder="hr@company.com or +971 50 123 4567" /></label>
      </section>

      <!-- reminders -->
      <section class="card" :class="{ off: !cfg.reminders }">
        <header><span class="ico">⏰</span><div><h4>Reminders</h4><small>Times are Pakistan time (this server's clock)</small></div>
          <label class="switch" title="Send reminders on WhatsApp"><input type="checkbox" v-model="cfg.reminders" /><i /></label></header>
        <div class="days" role="group" aria-label="Work days">
          <span>Work days</span>
          <button v-for="(d, i) in DAYS" :key="d" type="button" class="day" :class="{ on: (cfg.work_days || [0, 1, 2, 3, 4, 5]).includes(i) }"
            :aria-pressed="(cfg.work_days || [0, 1, 2, 3, 4, 5]).includes(i)" @click="toggleDay(i)">{{ d }}</button>
        </div>
        <div class="times">
          <label v-for="(t, i) in rounds" :key="i">Check-in {{ i + 1 }}<small v-if="i">optional</small><input v-model="rounds[i]" type="time" /></label>
          <label class="out">Check-out<input v-model="cfg.check_out" type="time" /></label>
        </div>
        <div class="two">
          <label>Send up to <small>minutes late</small><input v-model.number="cfg.window_min" type="number" min="15" max="720" /></label>
          <label>Only people who wrote in the last <small>days (0 = everyone)</small><input v-model.number="cfg.contact_days" type="number" min="0" max="365" /></label>
        </div>
        <ul class="facts">
          <li>Reminders go out only on the work days above (off days, like Sunday, get none).</li>
          <li>The first reminder asks people to check in as they start the day; later ones say the check-in is missing.</li>
          <li>They stop once a check-in is recorded, the person says they checked in on the app, or asked for leave that day.</li>
          <li>The check-out reminder goes to people still checked in.</li>
          <li>🛡️ To avoid a WhatsApp ban the bot only writes first to people who wrote to it recently.</li>
        </ul>
      </section>

      <!-- ConnectsPlus -->
      <section class="card" :class="{ off: !cfg.app_reminders || !cfg.reminders }">
        <header><span class="ico">📲</span><div><h4>{{ cfg.app_name }} reminders</h4><small>People only on {{ cfg.app_name }}</small></div>
          <label class="switch" :title="`Remind everyone ${cfg.app_name} lists as not checked in`"><input type="checkbox" v-model="cfg.app_reminders" /><i /></label></header>
        <label>Use the first <small>check-in times (1–4)</small><input v-model.number="cfg.app_reminder_rounds" type="number" min="1" max="4" /></label>
        <ul class="facts">
          <li>Right before sending, the bot asks {{ cfg.app_name }} who has not checked in, and reminds only them.</li>
          <li>People checked in but not out get the check-out reminder.</li>
          <li>⚠️ They never wrote to the bot, so every message raises the ban risk: keep this at 1.</li>
        </ul>
      </section>

      <!-- group photos -->
      <section class="card" :class="{ off: !cfg.group_attendance }">
        <header><span class="ico">👥</span><div><h4>Group photos</h4><small>Attendance from WhatsApp groups</small></div>
          <label class="switch" title="Record photos posted in these groups"><input type="checkbox" v-model="cfg.group_attendance" /><i /></label></header>
        <label>Group names <small>one per line, exactly as in WhatsApp</small><textarea v-model="groupsText" rows="3" placeholder="UAE NETKOM HSE PROGRAM" /></label>
        <ul class="facts">
          <li>The bot's number must be in the group.</li>
          <li>Everyone recognised in a photo is checked in at the time it was posted.</li>
          <li>The bot posts nothing in the group; results show on the WhatsApp group page.</li>
        </ul>
      </section>

      <!-- stored photos -->
      <section class="card" :class="{ off: !cfg.save_proofs }">
        <header><span class="ico">📷</span><div><h4>Stored photos and videos</h4><small>Proof of each check-in and check-out</small></div>
          <label class="switch" title="Keep the photo / video of each check-in and check-out"><input type="checkbox" v-model="cfg.save_proofs" /><i /></label></header>
        <label>Delete them after <small>days</small><input v-model.number="cfg.keep_days" type="number" min="1" max="3650" /></label>
        <ul class="facts">
          <li>Open them in Attendance records: tick one person, then <b>In</b> / <b>Out</b>.</li>
          <li>🔒 They show employees' faces: keep them only as long as you need.</li>
        </ul>
      </section>
    </div>

    <div class="wa-actions">
      <button @click="saveCfg">Save bot settings</button>
      <span v-if="cfgMsg" class="ok">{{ cfgMsg }}</span>
      <span v-if="error" class="err">{{ error }}</span>
    </div>
  </div>
</template>

<style scoped>
.power { display: flex; align-items: center; gap: 10px; font-size: 14px; }
.power.on b { color: #15803d; }
.power.off b { color: #b91c1c; }
.switch { position: relative; width: 52px; height: 28px; padding: 0; border: none; border-radius: 999px;
  background: #cbd5e1; cursor: pointer; transition: background .2s; }
.power.on .switch { background: #16a34a; }
.switch .knob { position: absolute; top: 3px; left: 3px; width: 22px; height: 22px; border-radius: 50%;
  background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.3); transition: left .2s; }
.power.on .switch .knob { left: 27px; }
.switch:disabled { opacity: .6; cursor: default; }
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
.cfg-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.cfg-head h3 { margin: 0 0 4px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 14px; margin-top: 14px; }
.card { display: flex; flex-direction: column; gap: 10px; padding: 14px 16px; border: 1px solid var(--line); border-radius: 14px;
  background: linear-gradient(180deg, rgba(45,212,191,.05), rgba(45,212,191,0)); transition: opacity .2s; }
.card.off > :not(header) { opacity: .45; }
.card header { display: flex; align-items: center; gap: 10px; }
.card header > div { flex: 1; min-width: 0; }
.card h4 { margin: 0; font-size: 15px; }
.card header small { color: var(--muted); font-size: 12px; }
.ico { width: 36px; height: 36px; flex: none; display: grid; place-items: center; border-radius: 10px; background: rgba(45,212,191,.1); font-size: 18px; }
.card label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--muted); }
.card label small { font-size: 11px; opacity: .8; }
.card input, .card textarea { width: 100%; min-width: 0; }
.card textarea { background: #071a1c; color: var(--text); border: 1px solid var(--line); border-radius: 10px; padding: 9px 12px; font: inherit; resize: vertical; }
.days { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); }
.days span { margin-right: 4px; }
.day { padding: 5px 10px; min-width: 44px; font-size: 12.5px; border-radius: 999px; background: transparent; color: var(--muted); border: 1px solid var(--line); }
.day.on { background: rgba(45,212,191,.16); color: #5eead4; border-color: rgba(45,212,191,.55); }
.times { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 8px; }
.times label.out { color: #5eead4; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.facts { margin: 0; padding-left: 18px; font-size: 12.5px; color: var(--muted); line-height: 1.55; }
.switch { position: relative; flex: none; width: 42px; height: 24px; cursor: pointer; }
.switch input { position: absolute; opacity: 0; width: 0; height: 0; }
.switch i { position: absolute; inset: 0; border-radius: 12px; background: #23393b; transition: background .2s; }
.switch i::after { content: ''; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #cbd5e1; transition: transform .2s; }
.switch input:checked + i { background: #14b8a6; }
.switch input:checked + i::after { transform: translateX(18px); background: #fff; }
.switch input:focus-visible + i { outline: 2px solid #5eead4; outline-offset: 2px; }
@media (max-width: 520px) { .two { grid-template-columns: 1fr; } .cards { grid-template-columns: 1fr; } }
.nowrap { white-space: nowrap; }
button.tiny { padding: 4px 10px; font-size: 12px; margin-right: 4px; }
</style>
