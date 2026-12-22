<script setup>
// Leave, forgotten-login, attendance-problem and "checked in on the app" requests employees sent the WhatsApp
// bot (last 30 days). HR approves or rejects; the bot tells the employee on WhatsApp.
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { ask } from '../dialog'

const req = ref({ leave: [], help: [], guest: [] })
const reqMsg = ref('')
const error = ref('')
let timer = null

async function loadReq() {
  try { req.value = { guest: [], ...(await api.get('/api/bot/requests')) }; error.value = '' } catch (e) { error.value = e.message }
}
async function decide(kind, item, approve) {
  error.value = ''; reqMsg.value = ''
  try {
    await api.put(`/api/bot/requests/${kind}/${item.id}`, { approve })
    reqMsg.value = `${item.name}: ${approve ? 'approved' : 'rejected'}. The employee is told on WhatsApp.`
    await loadReq()
  } catch (e) { error.value = e.message }
}
async function decideGuest(item, approve) {
  error.value = ''; reqMsg.value = ''
  try {
    await api.put(`/api/bot/requests/guest/${item.id}`, { approve })
    reqMsg.value = `${item.name || plus(item.phone)}: ${approve ? 'approved' : 'rejected'}. They are told on WhatsApp.`
    await loadReq()
  } catch (e) { error.value = e.message }
}
const plus = (p) => (p ? '+' + p : '')
async function remove(kind, item) {
  if (kind === 'guest') item = { ...item, name: item.name || plus(item.phone) }
  const what = kind === 'leave' ? `${item.name}'s leave request (${fmtDay(item.start)})` : `${item.name}: ${KIND[item.kind] || item.kind}`
  const extra = kind === 'leave' && item.status === 'approved' ? 'This leave was approved: after deleting, the day no longer counts as leave in Attendance.' : ''
  if (!(await ask({ title: 'Delete this request?', message: what,
    details: [extra.trim(), 'The employee is not told.'].filter(Boolean), ok: 'Delete', danger: true }))) return
  error.value = ''; reqMsg.value = ''
  try {
    await api.del(`/api/bot/requests/${kind}/${item.id}`)
    reqMsg.value = `Deleted ${what}.`
    await loadReq()
  } catch (e) { error.value = e.message }
}
const KIND = { login: 'Forgot login', problem: 'Attendance problem', app_checkin: 'Checked in on app', leave: 'Leave', reminder: 'Reminder times' }
const fmtDay = (d) => new Date(d + 'T00:00').toLocaleDateString(undefined, { day: '2-digit', month: 'short' })
const pendingCount = computed(() => req.value.leave.filter((x) => x.status === 'pending').length
  + req.value.help.filter((x) => x.status === 'pending').length
  + req.value.guest.filter((x) => x.status === 'pending').length)

onMounted(() => { loadReq(); timer = setInterval(loadReq, 30000) })
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="panel">
    <h2>Requests from WhatsApp <span v-if="pendingCount" class="badge warn">{{ pendingCount }} waiting</span></h2>
    <p class="muted">Employees ask for these in the chat in their own words. Approve or reject: the bot tells the employee on
      WhatsApp. Approved leave days show as <b>leave</b> (not absent) in Attendance. The list refreshes every 30 seconds.</p>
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
            <td class="nowrap">
              <button v-if="x.status !== 'approved'" class="tiny" :title="x.status === 'pending' ? '' : 'Change the decision: the employee is told'" @click="decide('leave', x, true)">Approve</button>
              <button v-if="x.status !== 'rejected'" class="tiny ghost" :title="x.status === 'pending' ? '' : 'Change the decision: the employee is told'" @click="decide('leave', x, false)">Reject</button>
              <button class="tiny danger" title="Delete" @click="remove('leave', x)">Delete</button></td>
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
            <td class="nowrap"><template v-if="x.kind !== 'app_checkin'">
              <button v-if="x.status !== 'approved'" class="tiny" @click="decide('help', x, true)">{{ x.kind === 'problem' ? 'Resolved' : 'Approve' }}</button>
              <button v-if="x.status !== 'rejected'" class="tiny ghost" @click="decide('help', x, false)">{{ x.kind === 'problem' ? 'Close' : 'Reject' }}</button></template>
              <button class="tiny danger" title="Delete" @click="remove('help', x)">Delete</button></td>
          </tr>
          <tr v-if="!req.help.length"><td colspan="6" class="muted">Nothing in the last 30 days.</td></tr>
        </tbody>
      </table>
    </div>
    <h4>📨 From numbers not registered in the portal</h4>
    <div class="wa-table">
      <table>
        <thead><tr><th>Name</th><th>WhatsApp</th><th>What</th><th>When</th><th>Their message</th><th>Status</th><th></th></tr></thead>
        <tbody>
          <tr v-for="x in req.guest" :key="'g' + x.id">
            <td>{{ x.name || '(no name)' }}</td><td class="nowrap">{{ plus(x.phone) }}</td><td>{{ KIND[x.kind] || x.kind }}</td>
            <td>{{ new Date(x.created_at).toLocaleString() }}</td><td class="muted">{{ x.note || '—' }}</td>
            <td><span class="badge" :class="{ warn: x.status === 'pending' }">{{ x.status }}</span></td>
            <td class="nowrap"><template v-if="x.kind !== 'app_checkin'">
              <button v-if="x.status !== 'approved'" class="tiny" @click="decideGuest(x, true)">{{ x.kind === 'problem' ? 'Resolved' : 'Approve' }}</button>
              <button v-if="x.status !== 'rejected'" class="tiny ghost" @click="decideGuest(x, false)">{{ x.kind === 'problem' ? 'Close' : 'Reject' }}</button></template>
              <button class="tiny danger" title="Delete" @click="remove('guest', x)">Delete</button></td>
          </tr>
          <tr v-if="!req.guest.length"><td colspan="7" class="muted">Nothing in the last 30 days.</td></tr>
        </tbody>
      </table>
    </div>
    <p class="muted small"><b>Not registered:</b> people who are not a registered person in the portal. Approve or reject
      (resolve or close a problem): the bot tells them on WhatsApp, the same way as employees. Approved leave is not
      added to Attendance, because they have no record there.</p>
    <p class="muted small"><b>Forgotten login:</b> after approving, give the employee their login details yourself (the bot tells
      them HR will contact them). <b>Attendance problem:</b> one the bot could not fix (e.g. "shows absent"); mark it resolved or
      close it and the employee is told. You can change a decision later (the employee is told again), or <b>Delete</b> a
      request to take it off the list (the employee is not told). <b>Checked in on app:</b> the employee told the bot they checked in on the app, so that
      day's reminders stopped. It is not a verified check-in here: compare with the app if needed.</p>
    <p v-if="reqMsg" class="ok">{{ reqMsg }}</p>
    <p v-if="error" class="err">{{ error }}</p>
  </div>

</template>

<style scoped>
.wa-table { overflow-x: auto; }
.wa-table td { padding: 6px 8px; }
.small { font-size: 13px; }
.nowrap { white-space: nowrap; }
h4 { margin: 18px 0 6px; }
button.tiny { padding: 4px 10px; font-size: 12px; margin-right: 4px; }
</style>
