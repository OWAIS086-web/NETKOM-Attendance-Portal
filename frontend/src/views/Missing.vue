<script setup>
// Today's missing attendance, straight from ConnectsPlus (GetAttendanceReminders):
// "Not checked in" = notMarked (not present), "Not checked out" = pendingCheckout. Refreshes every minute.
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'

const d = ref(null)
const error = ref('')
const loading = ref(false)
const q = ref('')
let timer = null

async function load(refresh = false) {
  loading.value = true
  try { d.value = await api.get('/api/attendance/missing' + (refresh ? '?refresh=true' : '')); error.value = '' }
  catch (e) { error.value = e.message }
  finally { loading.value = false }
}
onMounted(() => { load(); timer = setInterval(load, 60000) })
onBeforeUnmount(() => clearInterval(timer))

const match = (r) => !q.value || `${r.name} ${r.phone} ${r.resource_id}`.toLowerCase().includes(q.value.toLowerCase())
const notIn = computed(() => (d.value?.not_checked_in || []).filter(match))
const notOut = computed(() => (d.value?.not_checked_out || []).filter(match))
const LISTS = [
  { key: 'in', title: 'Not checked in (not present)', rows: notIn, cls: 'err', empty: 'Everyone has checked in.' },
  { key: 'out', title: 'Not checked out', rows: notOut, cls: 'warn', empty: 'No one is waiting to check out.' },
]
</script>

<template>
  <section class="panel">
    <div class="row" style="justify-content: space-between">
      <div>
        <h2 style="margin-bottom: 4px">Missing attendance</h2>
        <p class="muted" style="margin: 0">Live from ConnectsPlus{{ d?.date ? ' · ' + d.date : '' }}: who has not checked in today, and who checked in but has not checked out.
          WhatsApp reminders go only to numbers saved on the bot phone or people who wrote to the bot.</p>
      </div>
      <div class="row">
        <input v-model="q" placeholder="Search name or phone" />
        <button class="ghost" :disabled="loading" @click="load(true)">{{ loading ? 'Loading…' : 'Refresh' }}</button>
      </div>
    </div>
  </section>

  <p v-if="error" class="err">{{ error }}</p>

  <template v-if="d">
    <section class="stats">
      <div class="stat panel"><small>Not checked in</small><b class="err">{{ d.not_checked_in.length }}</b></div>
      <div class="stat panel"><small>Not checked out</small><b class="warn">{{ d.not_checked_out.length }}</b></div>
    </section>

    <section v-for="l in LISTS" :key="l.key" class="panel">
      <h3>{{ l.title }} <small class="muted">({{ l.rows.value.length }})</small></h3>
      <p v-if="!l.rows.value.length" class="muted">{{ q ? 'No match.' : l.empty }}</p>
      <div v-else class="scroll">
        <table>
          <thead><tr><th>#</th><th>Name</th><th>WhatsApp</th><th>Bot contact</th><th>ConnectsPlus ID</th></tr></thead>
          <tbody>
            <tr v-for="(r, i) in l.rows.value" :key="r.resource_id ?? r.name + i">
              <td class="muted">{{ i + 1 }}</td>
              <td><b>{{ r.name || '(no name)' }}</b></td>
              <td>{{ r.phone || '—' }}</td>
              <td>
                <span v-if="r.bot_contact !== null && r.bot_contact !== undefined" class="badge ok" title="Saved on the bot phone or wrote to the bot: gets WhatsApp reminders">✓ {{ r.bot_contact || 'Wrote' }}</span>
                <span v-else class="badge info" title="Not saved on the bot phone and never wrote to it: no WhatsApp reminder is sent (ban risk)">Not saved</span>
              </td>
              <td class="muted">{{ r.resource_id ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </template>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; margin-bottom: 16px; }
.stat { margin: 0; display: flex; flex-direction: column; gap: 4px; }
.stat small { color: var(--muted); text-transform: uppercase; font-size: 11px; letter-spacing: 1px; }
.stat b { font-size: 30px; line-height: 1.1; }
.scroll { overflow-x: auto; }
</style>
