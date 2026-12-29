<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import { ask } from '../../dialog'
import HsePhoto from './HsePhoto.vue'
import { ITEMS, when } from './hse'

const route = useRoute()
const router = useRouter()
const f = ref({ day: '', only: '' })
const fix = ref(null)      // person being corrected: { id, helmet, ... }
const page = ref(1)
const list = ref(null)
const open = ref(null)
const sel = ref(null)
const error = ref('')
const busy = ref(false)

async function load() {
  const q = new URLSearchParams({ page: page.value })
  if (f.value.day) q.set('day', f.value.day)
  if (f.value.only) q.set('only', f.value.only)
  try { list.value = await api.get(`/api/hse/photos?${q}`); error.value = '' } catch (e) { error.value = e.message }
}
async function show(id) {
  try { open.value = await api.get(`/api/hse/photos/${id}`); sel.value = null } catch (e) { error.value = e.message }
}
function close() { open.value = null; if (route.query.photo) router.replace('/hse/photos') }
watch(f, () => { page.value = 1; load() }, { deep: true })
watch(page, load)
let timer
onMounted(() => {
  load()
  if (route.query.photo) show(route.query.photo)
  timer = setInterval(() => { if (!open.value) load() }, 15000)
})
onBeforeUnmount(() => clearInterval(timer))

async function upload(ev) {
  const files = [...ev.target.files]
  ev.target.value = ''
  busy.value = true
  try {
    for (const file of files) {
      const fd = new FormData()
      fd.append('file', file)
      await api.form('/api/hse/upload', fd)
    }
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function startFix(p) { fix.value = { id: p.id, ...p.ppe, worker_id: p.worker_id } }
async function saveFix() {
  try {
    await api.put(`/api/hse/people/${fix.value.id}`, { helmet: fix.value.helmet, safety_jacket: fix.value.safety_jacket, blue_shirt: fix.value.blue_shirt, safety_shoes: fix.value.safety_shoes, worker_id: fix.value.worker_id || null })
    fix.value = null
    await show(open.value.id)
  } catch (e) { error.value = e.message }
}
async function recheck() { await api.json(`/api/hse/photos/${open.value.id}/recheck`, {}); close(); load() }
async function remove() {
  if (!(await ask({ title: 'Delete this photo?', message: 'The photo and its results are removed from HSE AI.', ok: 'Delete', danger: true }))) return
  await api.del(`/api/hse/photos/${open.value.id}`); close(); load()
}
const status = (p) => (p.status === 'done' ? (p.people.length ? (p.compliant ? ['All gear on', 'ok'] : ['Gear missing', 'bad']) : ['Nobody found', 'info'])
  : p.status === 'queued' ? ['Waiting', 'warn'] : ['Error', 'bad'])
</script>

<template>
  <div>
    <div class="panel">
      <div class="row">
        <input v-model="f.day" type="date" />
        <select v-model="f.only"><option value="">All photos</option><option value="problems">Only gear missing</option></select>
        <span class="grow" />
        <label class="upl"><input type="file" accept="image/*" multiple :disabled="busy" @change="upload" /><span>{{ busy ? 'Uploading…' : 'Check a photo' }}</span></label>
      </div>
      <p v-if="error" class="err">{{ error }}</p>
    </div>

    <div v-if="list" class="grid">
      <button v-for="p in list.items" :key="p.id" class="card" @click="show(p.id)">
        <HsePhoto :photo="p" />
        <div class="meta">
          <span class="badge" :class="status(p)[1]">{{ status(p)[0] }}</span>
          <small class="muted">{{ p.people?.length || 0 }} workers · {{ when(p.taken_at) }}</small>
          <small v-if="p.sender" class="muted">{{ p.sender }}</small>
        </div>
      </button>
      <p v-if="!list.items.length" class="muted">No photos yet.</p>
    </div>
    <div v-if="list && list.total > list.per_page" class="row pager">
      <button class="ghost" :disabled="page === 1" @click="page--">‹ Previous</button>
      <span class="muted">Page {{ page }} of {{ Math.ceil(list.total / list.per_page) }}</span>
      <button class="ghost" :disabled="page * list.per_page >= list.total" @click="page++">Next ›</button>
    </div>

    <div v-if="open" class="modal" @click.self="close">
      <div class="panel sheet">
        <div class="row"><h3>Photo {{ open.id }} · {{ when(open.taken_at) }}</h3><span class="grow" /><button class="ghost" @click="close">Close</button></div>
        <div class="two">
          <HsePhoto :photo="open" :selected="sel" @pick="(id) => (sel = id)" />
          <div>
            <p v-if="open.names" class="muted names"><b>Written in the group:</b><br />{{ open.names }}</p>
            <p v-if="open.status !== 'done'" class="warn">{{ open.status === 'queued' ? 'Waiting to be checked…' : open.error }}</p>
            <div v-else class="x-scroll"><table>
              <thead><tr><th>#</th><th>Worker</th><th v-for="[k, , ico] in ITEMS" :key="k" :title="k">{{ ico }}</th><th /></tr></thead>
              <tbody>
                <tr v-for="(p, i) in open.people" :key="p.id" :class="{ sel: sel === p.id }" @click="sel = p.id">
                  <td>{{ i + 1 }}</td>
                  <td>{{ p.name || 'Unknown' }}<small v-if="p.reviewed" class="muted"> · corrected</small></td>
                  <template v-if="fix?.id === p.id">
                    <td v-for="[k] in ITEMS" :key="k"><input v-model="fix[k]" type="checkbox" @click.stop /></td>
                  </template>
                  <td v-for="[k] in ITEMS" v-else :key="k" :class="p.ppe[k] ? 'ok' : 'err'">{{ p.ppe[k] ? '✓' : '✗' }}</td>
                  <td>
                    <template v-if="fix?.id === p.id"><button class="tiny" @click.stop="saveFix">Save</button><button class="ghost tiny" @click.stop="fix = null">✕</button></template>
                    <button v-else class="ghost tiny" title="Correct this result" @click.stop="startFix(p)">Fix</button>
                  </td>
                </tr>
              </tbody>
            </table></div>
            <div class="row act">
              <button class="ghost" @click="recheck">Check again</button>
              <button class="danger" @click="remove">Delete</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.grow { flex: 1; }
.upl input { display: none; }
.upl span { display: inline-block; background: linear-gradient(180deg, #fcd34d, #f59e0b); color: #3b1d00; border-radius: 10px; padding: 9px 16px; font-weight: 600; cursor: pointer; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 14px; }
.card { background: var(--panel); color: var(--text); border: 1px solid var(--line); border-radius: 14px; padding: 8px; text-align: left; font-weight: 400; display: flex; flex-direction: column; gap: 6px; }
.meta { display: flex; flex-direction: column; gap: 2px; }
.pager { justify-content: center; margin-top: 14px; }
.modal { position: fixed; inset: 0; background: rgba(0,0,0,.6); z-index: 80; display: grid; place-items: center; padding: 16px; }
.sheet { width: min(1200px, 100%); max-height: 94vh; overflow: auto; margin: 0; }
.two { display: grid; grid-template-columns: minmax(0, 3fr) minmax(260px, 2fr); gap: 16px; }
@media (max-width: 800px) { .two { grid-template-columns: 1fr; } }
.names { white-space: pre-line; font-size: 13px; }
th { text-align: left; color: var(--muted); padding: 6px; } td { padding: 6px; border-top: 1px solid var(--line); cursor: pointer; }
tr.sel td { background: rgba(251,191,36,.12); }
.act { margin-top: 14px; }
button.tiny { padding: 3px 8px; font-size: 12px; margin-right: 4px; }
</style>
