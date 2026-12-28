<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api'
import { ask } from '../../dialog'
import { when } from './hse'

const d = ref(null)
const q = ref('')
const error = ref('')
const thumbs = ref({})
const add = ref({ name: '', employee_id: '', phone: '', file: null })
const adding = ref(false)
let timer

async function load() {
  try { d.value = await api.get('/api/hse/workers'); error.value = '' } catch (e) { error.value = e.message }
  if (d.value?.job.running) { clearTimeout(timer); timer = setTimeout(load, 2000) }
}
onMounted(load)
onBeforeUnmount(() => { clearTimeout(timer); Object.values(thumbs.value).forEach(URL.revokeObjectURL) })
async function thumb(w) {
  if (thumbs.value[w.id] !== undefined) return
  thumbs.value[w.id] = ''
  try { thumbs.value[w.id] = URL.createObjectURL(await api.blob(`/api/hse/workers/${w.id}/photo`)) } catch { /* no photo */ }
}
async function importAll() {
  try { await api.json('/api/hse/workers/import', {}); load() } catch (e) { error.value = e.message }
}
async function save() {
  adding.value = true
  try {
    const fd = new FormData()
    for (const k of ['name', 'employee_id', 'phone']) fd.append(k, add.value[k])
    fd.append('file', add.value.file)
    await api.form('/api/hse/workers', fd)
    add.value = { name: '', employee_id: '', phone: '', file: null }
    load()
  } catch (e) { error.value = e.message } finally { adding.value = false }
}
async function remove(w) {
  if (!(await ask({ title: `Remove ${w.name}?`, message: 'Their face is removed from HSE AI. Their past results stay, as Unknown.', ok: 'Remove', danger: true }))) return
  await api.del(`/api/hse/workers/${w.id}`); load()
}
const shown = computed(() => {
  const s = q.value.trim().toLowerCase()
  const items = d.value?.items || []
  return s ? items.filter((w) => w.name.toLowerCase().includes(s) || (w.employee_id || '').includes(s)) : items
})
</script>

<template>
  <div>
    <div class="panel">
      <h3>Workers HSE AI knows by face</h3>
      <p class="muted small">HSE AI has its own list of workers, separate from Rehnuma. Import them from the <b>user-data</b> folder
        (photo files named <code>Name-EmployeeID.jpg</code>), or add one by hand below.</p>
      <div v-if="d" class="row">
        <button :disabled="d.job.running" @click="importAll">{{ d.job.running ? `Importing ${d.job.done}/${d.job.total}…` : `Import from user-data (${d.user_data_files} photos)` }}</button>
        <span v-if="!d.job.running && d.job.total" class="ok">Last import: {{ d.job.added }} added or updated<span v-if="d.job.no_face.length" class="warn">, no face found in {{ d.job.no_face.length }}</span>.</span>
      </div>
      <p v-if="d && d.job.no_face.length && !d.job.running" class="muted small">No face found: {{ d.job.no_face.join(', ') }}</p>
      <p v-if="error" class="err">{{ error }}</p>
    </div>

    <div class="panel">
      <h3>Add a worker</h3>
      <div class="row">
        <input v-model="add.name" placeholder="Full name" />
        <input v-model="add.employee_id" placeholder="Employee ID" />
        <input v-model="add.phone" placeholder="Phone (optional)" />
        <input type="file" accept="image/*" @change="(e) => (add.file = e.target.files[0])" />
        <button :disabled="adding || !add.name || !add.file" @click="save">Add</button>
      </div>
    </div>

    <div class="panel">
      <div class="row"><h3 style="margin: 0">{{ d?.items.length || 0 }} workers</h3><span class="grow" /><input v-model="q" placeholder="Search name or ID" /></div>
      <div class="cards">
        <div v-for="w in shown" :key="w.id" class="wcard" @vue:mounted="thumb(w)">
          <img v-if="thumbs[w.id]" :src="thumbs[w.id]" alt="" />
          <div v-else class="ph">{{ w.name.slice(0, 1) }}</div>
          <div class="info">
            <b>{{ w.name }}</b>
            <small class="muted">{{ w.employee_id || 'no ID' }}</small>
            <small class="muted">Seen in {{ w.photos }} photos<span v-if="w.last_seen"> · last {{ when(w.last_seen) }}</span></small>
          </div>
          <button class="danger tiny" title="Remove" @click="remove(w)">✕</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.grow { flex: 1; }
.small { font-size: 13px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; margin-top: 12px; }
.wcard { display: flex; gap: 10px; align-items: center; border: 1px solid var(--line); border-radius: 12px; padding: 8px; }
.wcard img, .ph { width: 52px; height: 52px; border-radius: 10px; object-fit: cover; flex: none; }
.ph { display: grid; place-items: center; background: #134e4a; font-weight: 700; }
.info { display: flex; flex-direction: column; flex: 1; min-width: 0; }
.info b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
button.tiny { padding: 4px 9px; font-size: 12px; }
</style>
