<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { api, ymd, download, PPE_ITEMS } from '../api'

const start = ref(ymd(new Date(Date.now() - 6 * 864e5)))
const end = ref(ymd(new Date()))
const siteId = ref('')
const sites = ref([])
const rep = ref(null)
const error = ref('')
const loading = ref(false)
const label = Object.fromEntries(PPE_ITEMS.map((i) => [i.key, i.label]))

const query = computed(() => `start=${start.value}&end=${end.value}${siteId.value ? `&site_id=${siteId.value}` : ''}`)
async function load() {
  error.value = ''
  loading.value = true
  try { rep.value = await api.get(`/api/reports/ppe?${query.value}`) } catch (e) { error.value = e.message; rep.value = null }
  loading.value = false
}
const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0)
const excel = () => download(`/api/reports/ppe.xlsx?${query.value}`, `ppe_${start.value}_${end.value}.xlsx`).catch((e) => (error.value = e.message))

onMounted(async () => {
  try { sites.value = await api.get('/api/sites') } catch (e) { error.value = e.message }
  load()
})
watch([start, end, siteId], load)
</script>

<template>
  <div class="panel">
    <h2>PPE report</h2>
    <p class="muted">Who was missing a helmet, safety jacket, blue shirt or safety shoes when they checked in, by day and site.</p>
    <div class="row">
      <input v-model="start" type="date" aria-label="From" /><span class="muted">to</span><input v-model="end" type="date" aria-label="To" />
      <select v-model="siteId" aria-label="Site"><option value="">All sites</option><option v-for="s in sites" :key="s.id" :value="s.id">{{ s.name }}</option></select>
      <button class="ghost" style="margin-left: auto" :disabled="!rep" @click="excel">Download Excel</button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="loading" class="muted">Loading…</p>
  </div>

  <template v-if="rep">
    <section class="stats">
      <div class="panel stat"><small>Check-ins checked</small><b>{{ rep.totals.checked }}</b></div>
      <div class="panel stat"><small>Full PPE</small><b class="ok">{{ pct(rep.totals.compliant, rep.totals.checked) }}%</b>
        <span class="muted">{{ rep.totals.compliant }} people</span></div>
      <div v-for="it in PPE_ITEMS" :key="it.key" class="panel stat"><small>No {{ it.label.toLowerCase() }}</small>
        <b :class="rep.totals[it.key] ? 'err' : ''">{{ rep.totals[it.key] }}</b></div>
    </section>

    <div class="panel scroll">
      <h3>By day and site</h3>
      <p v-if="!rep.by_day.length" class="muted">No photo check-ins in this range.</p>
      <table v-else>
        <thead><tr><th>Date</th><th>Site</th><th>Checked</th><th>Full PPE</th><th v-for="it in PPE_ITEMS" :key="it.key">No {{ it.label.toLowerCase() }}</th></tr></thead>
        <tbody><tr v-for="r in rep.by_day" :key="r.day + r.site">
          <td>{{ r.day }}</td><td>{{ r.site }}</td><td>{{ r.checked }}</td>
          <td><div class="bar"><i :style="{ width: pct(r.compliant, r.checked) + '%' }" /></div> {{ pct(r.compliant, r.checked) }}%</td>
          <td v-for="it in PPE_ITEMS" :key="it.key" :class="{ err: r[it.key] }">{{ r[it.key] || '–' }}</td>
        </tr></tbody>
      </table>
    </div>

    <div class="panel scroll">
      <h3>Who was missing PPE ({{ rep.violations.length }})</h3>
      <p v-if="!rep.violations.length" class="ok">Nobody. Everyone had full PPE.</p>
      <table v-else>
        <thead><tr><th>Date</th><th>Time</th><th>Name</th><th>Code</th><th>Site</th><th>Missing</th></tr></thead>
        <tbody><tr v-for="v in rep.violations" :key="v.day + v.person_id">
          <td>{{ v.day }}</td><td>{{ v.check_in.slice(11, 16) }}</td><td>{{ v.name }}</td><td>{{ v.employee_code }}</td><td>{{ v.site }}</td>
          <td><span v-for="m in v.missing" :key="m" class="badge bad">{{ label[m] }}</span></td>
        </tr></tbody>
      </table>
    </div>
  </template>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat { margin: 0; display: flex; flex-direction: column; gap: 4px; }
.stat small { color: var(--muted); text-transform: uppercase; font-size: 11px; letter-spacing: 1px; }
.stat b { font-size: 28px; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); font-size: 14px; white-space: nowrap; }
.badge { margin-right: 4px; }
.bar { display: inline-block; width: 70px; height: 8px; background: #0b1220; border-radius: 4px; vertical-align: middle; margin-right: 6px; }
.bar i { display: block; height: 100%; background: var(--ok); border-radius: 4px; }
</style>
