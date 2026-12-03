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
    const r = await api.put('/api/whatsapp/employees', rows.value.map((r) => ({ person_id: r.person_id, phone: r.phone })))
    saved.value = `Saved ${r.saved} authorized number${r.saved === 1 ? '' : 's'}`
    await refresh()
  } catch (e) { error.value = e.message }
}
onMounted(() => { refresh(); loadRows().catch((e) => (error.value = e.message)); timer = setInterval(refresh, 2000) })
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
        <thead><tr><th>Employee</th><th>Code</th><th>WhatsApp number</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.person_id">
            <td>{{ r.name }}</td>
            <td class="muted">{{ r.employee_code || '—' }}</td>
            <td><input v-model="r.phone" placeholder="+92…" inputmode="tel" /></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="3" class="muted">Register people first.</td></tr>
        </tbody>
      </table>
    </div>
    <div class="wa-actions">
      <button :disabled="!rows.length" @click="savePhones">Save numbers</button>
      <span v-if="saved" class="ok">{{ saved }}</span>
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
</style>
