<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api'
import { ask } from '../../dialog'

const st = ref(null)
const error = ref('')
const busy = ref(false)
const group = ref('')
let timer
async function load() {
  try {
    st.value = await api.get('/api/hse/whatsapp')
    if (!group.value) group.value = st.value.group
    error.value = ''
  } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = setInterval(load, 3000) })
onBeforeUnmount(() => clearInterval(timer))
async function act(fn) {
  busy.value = true
  try { st.value = await fn() } catch (e) { error.value = e.message } finally { busy.value = false }
}
const start = () => act(() => api.json('/api/hse/whatsapp/start', {}))
const sync = () => act(() => api.json('/api/hse/whatsapp/sync', {}))
const stop = () => act(() => api.json('/api/hse/whatsapp/stop', {}))
const setGroup = () => act(() => api.put('/api/hse/whatsapp/group', { group: group.value }))
async function power(on) {
  if (!on && !(await ask({ title: 'Turn HSE WhatsApp OFF?', message: 'HSE AI stops reading the group and stays off after restarts until you turn it ON.', ok: 'Turn OFF', danger: true }))) return
  act(() => api.put('/api/hse/whatsapp/enabled', { enabled: on }))
}
async function unlink() {
  if (!(await ask({ title: 'Unlink HSE WhatsApp?', message: 'HSE AI signs out from the phone. You will need to scan a new QR code. Rehnuma is not affected.', ok: 'Unlink', danger: true }))) return
  act(() => api.json('/api/hse/whatsapp/unlink', {}))
}
const label = () => ({ connected: ['Connected', 'ok'], qr: ['Scan the QR code', 'warn'], starting: ['Starting…', 'info'],
  disconnected: ['Reconnecting…', 'warn'], logged_out: ['Signed out', 'bad'], stopped: ['Stopped', 'info'] })[st.value?.state] || [st.value?.state, 'info']
</script>

<template>
  <div class="panel" v-if="st">
    <div class="row">
      <h3 style="margin: 0">HSE WhatsApp</h3>
      <span class="grow" />
      <label class="pw"><input type="checkbox" :checked="st.enabled" :disabled="busy" @change="power($event.target.checked)" /> {{ st.enabled ? 'ON' : 'OFF' }}</label>
    </div>
    <p class="muted">HSE AI links to the bot phone as its <b>own linked device</b>, separate from Rehnuma. It reads <b>only</b> the group below,
      never private chats or other groups, and it is <b>silent</b>: it never writes, reacts or shows blue ticks in WhatsApp.
      Photos posted in the group appear on <router-link to="/hse/photos">Site photos</router-link>.</p>

    <p v-if="!st.installed" class="err">The bot's Python with neonize was not found, so HSE WhatsApp cannot start.</p>
    <p v-else-if="!st.api_key_set" class="err">The server has no DEVICE_API_KEY (run_all.bat sets it). Start the portal with run_all.bat.</p>

    <div class="row">
      <span class="badge" :class="label()[1]">{{ label()[0] }}</span>
      <span v-if="st.state === 'connected' && st.group_found === false" class="warn">The phone is not in a group named "{{ st.group }}".</span>
      <span v-if="st.state === 'connected' && st.group_found" class="ok">Watching "{{ st.group }}".</span>
    </div>

    <div v-if="st.state === 'qr' && st.qr" class="qr">
      <img :src="`data:image/png;base64,${st.qr}`" alt="QR code" />
      <p class="muted">On the bot phone: WhatsApp → <b>Linked devices</b> → <b>Link a device</b>, then scan this code.
        Rehnuma stays linked; this adds a second device for HSE AI.</p>
    </div>

    <div class="row act">
      <button v-if="!st.running" :disabled="busy || !st.enabled || !st.installed || !st.api_key_set" @click="start">{{ st.linked ? 'Start' : 'Link (show QR code)' }}</button>
      <button v-else class="ghost" :disabled="busy" @click="stop">Stop</button>
      <button v-if="st.running && st.state === 'connected'" :disabled="busy" title="One time: every photo the group has from the last 90 days" @click="sync">Fetch older photos</button>
      <button v-if="st.linked" class="danger" :disabled="busy" @click="unlink">Unlink</button>
    </div>

    <p v-if="st.sync_note" class="note">{{ st.sync_note }}</p>
    <p class="muted small">The first time HSE AI is connected it fetches the group's older photos once (up to 90 days back), then checks
      new photos as they are posted. Photos posted while it was off come in when it reconnects. To fetch again, press <b>Fetch older photos</b>
      (keep the bot phone online).</p>

    <h4>Group</h4>
    <div class="row">
      <input v-model="group" style="min-width: 280px" />
      <button class="ghost" :disabled="busy || !group.trim() || group === st.group" @click="setGroup">Save</button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
  </div>
</template>

<style scoped>
.grow { flex: 1; }
.pw { display: flex; gap: 6px; align-items: center; font-weight: 600; }
.qr { display: flex; gap: 18px; align-items: center; flex-wrap: wrap; margin: 14px 0; }
.qr img { width: 240px; background: #fff; border-radius: 12px; padding: 8px; }
.qr p { max-width: 380px; }
.act { margin: 14px 0; }
.note { border-left: 3px solid #fbbf24; padding: 6px 10px; background: rgba(251,191,36,.08); border-radius: 6px; }
.small { font-size: 13px; }
</style>
