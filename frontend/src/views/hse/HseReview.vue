<script setup>
// Check what HSE AI saw, worker by worker, and fix it. Every saved answer is a training example.
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../../api'
import HsePhoto from './HsePhoto.vue'
import { ITEMS, when } from './hse'

const route = useRoute()
const source = ref('training')
const queue = ref([])
const counts = ref({ left: 0, reviewed: 0 })
const photo = ref(null)
const forms = ref({})
const sel = ref(null)
const workers = ref([])
const error = ref('')
const saving = ref(false)
const search = ref('')

function edit(p) {
  forms.value = Object.fromEntries(p.people.map((x) => [x.id, {
    helmet: x.ppe.helmet, safety_jacket: x.ppe.safety_jacket, blue_shirt: x.ppe.blue_shirt, safety_shoes: x.ppe.safety_shoes,
    worker_id: x.worker_id || 0, not_a_person: false,
  }]))
  sel.value = p.people[0]?.id ?? null
}
async function next() {
  error.value = ''
  try {
    const r = await api.get(`/api/hse/review?source=${source.value}`)
    queue.value = r.items
    counts.value = { left: r.left, reviewed: r.reviewed }
    photo.value = r.items[0] || null
    if (photo.value) edit(photo.value)
  } catch (e) { error.value = e.message }
}
async function openPhoto(id) {
  photo.value = await api.get(`/api/hse/photos/${id}`)
  edit(photo.value)
}
onMounted(async () => {
  workers.value = (await api.get('/api/hse/workers')).items
  if (route.query.photo) await openPhoto(route.query.photo)
  else await next()
})

async function save() {
  saving.value = true
  try {
    for (const [id, body] of Object.entries(forms.value)) await api.put(`/api/hse/people/${id}`, { ...body, worker_id: body.worker_id || null })
    await next()
  } catch (e) { error.value = e.message } finally { saving.value = false }
}
const allOk = (v) => { for (const f of Object.values(forms.value)) for (const [k] of ITEMS) f[k] = v }
const shown = computed(() => {
  const q = search.value.trim().toLowerCase()
  return q ? workers.value.filter((w) => w.name.toLowerCase().includes(q) || (w.employee_id || '').includes(q)) : workers.value
})
const people = computed(() => photo.value?.people || [])
</script>

<template>
  <div>
    <div class="panel">
      <div class="row">
        <h3 style="margin: 0">Review & correct</h3>
        <span class="grow" />
        <select v-model="source" @change="next"><option value="training">Training photos</option><option value="live">Group photos</option><option value="all">All</option></select>
        <span class="muted">{{ counts.reviewed }} workers reviewed · {{ counts.left }} left</span>
      </div>
      <p class="muted small">Look at each numbered worker, set what they really wear, choose who it is if you know, then <b>Save & next</b>.
        After about 30 reviewed workers (with both yes and no answers) open <router-link to="/hse/training">Training</router-link> and press Train.</p>
      <p v-if="error" class="err">{{ error }}</p>
    </div>

    <div v-if="photo" class="panel two">
      <div>
        <HsePhoto :photo="photo" :selected="sel" @pick="(id) => (sel = id)" />
        <p class="muted small">Photo {{ photo.id }} · {{ when(photo.taken_at) }} <span v-if="photo.sender">· {{ photo.sender }}</span></p>
        <p v-if="photo.names" class="names muted"><b>Written in the group:</b><br />{{ photo.names }}</p>
      </div>
      <div>
        <div class="row quick">
          <button class="ghost tiny" @click="allOk(true)">Everyone has all gear</button>
          <button class="ghost tiny" @click="allOk(false)">Clear all</button>
        </div>
        <p v-if="!people.length" class="muted">Nobody was found in this photo. <button class="ghost tiny" @click="next">Skip</button></p>
        <div v-for="(p, i) in people" :key="p.id" class="who" :class="{ sel: sel === p.id, off: forms[p.id]?.not_a_person }" @click="sel = p.id">
          <div class="row">
            <b>#{{ i + 1 }}</b>
            <select v-model.number="forms[p.id].worker_id" class="wsel" @click.stop>
              <option :value="0">Unknown worker</option>
              <option v-for="w in shown" :key="w.id" :value="w.id">{{ w.name }}{{ w.employee_id ? ' · ' + w.employee_id : '' }}</option>
            </select>
            <small v-if="p.face_score != null" class="muted" title="face match score">{{ p.name ? 'face ' + p.face_score : '' }}</small>
          </div>
          <div class="chips">
            <label v-for="[k, label, ico] in ITEMS" :key="k" class="chip" :class="forms[p.id][k] ? 'yes' : 'no'">
              <input v-model="forms[p.id][k]" type="checkbox" />{{ ico }} {{ label }}
              <small v-if="forms[p.id][k] !== p.detected[k]" title="changed from what HSE AI saw">✎</small>
            </label>
          </div>
          <label class="muted small np"><input v-model="forms[p.id].not_a_person" type="checkbox" /> Not a worker (wrong box)</label>
        </div>
        <input v-if="people.length" v-model="search" placeholder="Search workers for the lists…" class="search" />
        <div class="row act">
          <button :disabled="saving" @click="save">{{ saving ? 'Saving…' : 'Save & next' }}</button>
          <button class="ghost" :disabled="saving" @click="next">Skip</button>
        </div>
      </div>
    </div>
    <div v-else class="panel muted">Nothing to review. Import the training photos on the <router-link to="/hse/training">Training</router-link> page, or wait for group photos.</div>
  </div>
</template>

<style scoped>
.grow { flex: 1; }
.small { font-size: 13px; }
.two { display: grid; grid-template-columns: minmax(0, 3fr) minmax(300px, 2fr); gap: 16px; }
@media (max-width: 900px) { .two { grid-template-columns: 1fr; } }
.names { white-space: pre-line; font-size: 13px; }
.who { border: 1px solid var(--line); border-radius: 12px; padding: 10px; margin-bottom: 10px; cursor: pointer; }
.who.sel { border-color: #fbbf24; box-shadow: 0 0 0 2px rgba(251,191,36,.25); }
.who.off { opacity: .5; }
.wsel { flex: 1; min-width: 0; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 4px; }
.chip { display: inline-flex; align-items: center; gap: 4px; padding: 5px 10px; border-radius: 999px; font-size: 13px; cursor: pointer; user-select: none; border: 1px solid; }
.chip input { display: none; }
.chip.yes { background: #14532d; color: #bbf7d0; border-color: #22c55e; }
.chip.no { background: #4c0519; color: #fecdd3; border-color: #f43f5e; }
.np { display: flex; gap: 6px; align-items: center; }
button.tiny { padding: 5px 10px; font-size: 13px; }
.quick { margin-bottom: 10px; }
.search { width: 100%; margin: 4px 0 10px; }
.act { margin-top: 6px; }
</style>
