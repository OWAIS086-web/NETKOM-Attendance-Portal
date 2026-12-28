<script setup>
// Saved contacts: only the numbers that chatted with the bot (GET /api/bot/contacts, chatted = true), with the
// name saved on the bot phone when there is one. The bot sends the list every 30 minutes while it is connected.
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'

const rows = ref([])
const error = ref('')
const loading = ref(false)
const q = ref('')

async function load() {
  loading.value = true
  try { rows.value = (await api.get('/api/bot/contacts')).filter((r) => r.chatted); error.value = '' }
  catch (e) { error.value = e.message }
  finally { loading.value = false }
}
// Sync: the bot reads WhatsApp again (saved contacts + who chatted) within ~30 seconds, then the list reloads.
const sync = ref({ requested_at: null, done_at: null, note: '', pending: false })
const syncMsg = ref('')
let timer = null
async function loadSync() {
  try { sync.value = await api.get('/api/bot/contacts/sync') } catch { /* older portal */ }
}
async function startSync() {
  syncMsg.value = ''
  try {
    await api.json('/api/bot/contacts/sync', {})
    await loadSync()
    clearInterval(timer)
    let tries = 0
    timer = setInterval(async () => {
      await loadSync()
      if (!sync.value.pending) { clearInterval(timer); await load(); syncMsg.value = 'Synced: ' + sync.value.note }
      else if (++tries > 24) { clearInterval(timer); syncMsg.value = 'The bot has not answered yet. Is it connected?' }
    }, 5000)
  } catch (e) { error.value = e.message }
}
const when = (t) => (t ? new Date(t).toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '')
onMounted(() => { load(); loadSync() })
onBeforeUnmount(() => clearInterval(timer))

const counts = computed(() => ({
  all: rows.value.length,
  saved: rows.value.filter((r) => r.saved).length,
}))
const list = computed(() => rows.value.filter((r) =>
  !q.value || `${r.name} ${r.phone} ${r.employee_id || ''}`.toLowerCase().includes(q.value.toLowerCase())))
const plus = (p) => (p ? '+' + p : '')
</script>

<template>
  <section class="panel">
    <div class="row" style="justify-content: space-between">
      <div>
        <h2 style="margin-bottom: 4px">Saved contacts</h2>
        <p class="muted" style="margin: 0">Everyone who chatted with the bot at least once (with the name saved on
          the bot phone). Updated by the bot every 30 minutes.</p>
      </div>
      <div class="row">
        <input v-model="q" placeholder="Search name or number" />
        <button :disabled="sync.pending" @click="startSync">{{ sync.pending ? 'Syncing…' : 'Sync from WhatsApp' }}</button>
        <button class="ghost" :disabled="loading" @click="load">{{ loading ? 'Loading…' : 'Refresh' }}</button>
      </div>
    </div>
  </section>

  <p v-if="error" class="err">{{ error }}</p>
  <p v-if="syncMsg" class="ok">{{ syncMsg }}</p>
  <p v-else-if="sync.done_at" class="muted small">Last sync {{ when(sync.done_at) }}: {{ sync.note }}</p>

  <section class="stats">
    <div class="stat panel"><small>Chatted with bot</small><b class="acc">{{ counts.all }}</b></div>
    <div class="stat panel"><small>Also saved on phone</small><b class="ok">{{ counts.saved }}</b></div>
  </section>

  <section class="panel">
    <p v-if="!loading && !list.length" class="muted">{{ rows.length ? 'No match.' : 'No one has chatted with the bot yet.' }}</p>
    <div v-else class="scroll">
      <table>
        <thead><tr><th>#</th><th>Name</th><th>WhatsApp number</th><th>Employee ID</th><th>Saved on phone</th></tr></thead>
        <tbody>
          <tr v-for="(r, i) in list" :key="r.phone">
            <td class="muted">{{ i + 1 }}</td>
            <td><b>{{ r.name || '(no name)' }}</b>
              <div v-if="r.told_name && !r.saved" class="muted small">told the bot</div></td>
            <td>{{ plus(r.phone) }}</td>
            <td>{{ r.employee_id || '—' }}</td>
            <td><span class="badge" :class="r.saved ? 'ok' : 'info'">{{ r.saved ? 'Yes' : 'No' }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; margin-bottom: 16px; }
.stat { margin: 0; display: flex; flex-direction: column; gap: 4px; }
.stat small { color: var(--muted); text-transform: uppercase; font-size: 11px; letter-spacing: 1px; }
.stat b { font-size: 30px; line-height: 1.1; } .acc { color: var(--acc); }
.scroll { overflow-x: auto; }
.small { font-size: 13px; }
</style>
