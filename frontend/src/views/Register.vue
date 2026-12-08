<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api, LOCATION } from '../api'
import Avatar from '../components/Avatar.vue'
import BulkRegister from '../components/BulkRegister.vue'

const people = ref([])
const search = ref('')
const name = ref('')
const code = ref('')
const file = ref(null)
const preview = ref('')
const natural = ref({ w: 1, h: 1 })
const phase = ref('idle')        // idle | ready | scanning | done | failed
const stageIdx = ref(0)
const result = ref(null)
const error = ref('')
const dragging = ref(false)
const version = ref(0)
const nameInput = ref(null)
let timer = null

const STAGES = ['Detecting face…', 'Aligning facial landmarks…', 'Extracting biometric face print…', 'Encrypting & saving profile…']
const step = computed(() => (phase.value === 'done' ? 3 : file.value && name.value.trim() ? 2 : file.value ? 1 : 0))
const location = ref('inside')           // for the single-person form
const locFilter = ref('all')             // all | inside | outside
const filtered = computed(() => people.value.filter((p) =>
  (locFilter.value === 'all' || p.work_location === locFilter.value) &&
  (p.name + ' ' + (p.employee_code || '')).toLowerCase().includes(search.value.toLowerCase())))
const officeCount = computed(() => people.value.filter((p) => p.work_location === 'inside').length)

const load = async () => (people.value = await api.get('/api/people'))

async function setLocation(p, loc) {
  const old = p.work_location
  p.work_location = loc
  try { await api.patch(`/api/people/${p.id}`, { work_location: loc }) } catch (e) { p.work_location = old; error.value = e.message }
}
async function setShown(loc) {
  const ids = filtered.value.map((p) => p.id)
  if (!ids.length || !confirm(`Set ${ids.length} ${ids.length === 1 ? 'person' : 'people'} to ${LOCATION[loc].label}?`)) return
  await api.put('/api/people/work_location', { person_ids: ids, work_location: loc })
  await load()
}

function setFile(f) {
  if (!f || !f.type.startsWith('image/')) return (error.value = 'Please choose an image file.')
  if (preview.value) URL.revokeObjectURL(preview.value)
  file.value = f
  preview.value = URL.createObjectURL(f)
  phase.value = 'ready'
  result.value = null
  error.value = ''
}
const pick = (e) => setFile(e.target.files[0])
function drop(e) { dragging.value = false; setFile(e.dataTransfer.files[0]) }
function onImg(e) { natural.value = { w: e.target.naturalWidth, h: e.target.naturalHeight } }

// View region in image pixels: the centred square before saving, the face after.
const region = computed(() => {
  const { w, h } = natural.value
  if (phase.value === 'done' && result.value) {
    const [x, y, fw, fh] = result.value.face
    return { cx: x + fw / 2, cy: y + fh / 2, side: Math.max(fw, fh) * 1.9 }
  }
  return { cx: w / 2, cy: h / 2, side: Math.min(w, h) }
})
const imgStyle = computed(() => {
  const { w, h } = natural.value
  const { cx, cy, side } = region.value
  return { width: (w / side) * 100 + '%', height: (h / side) * 100 + '%',
    left: (-(cx - side / 2) / side) * 100 + '%', top: (-(cy - side / 2) / side) * 100 + '%' }
})
const landmarks = computed(() => {
  if (phase.value !== 'done' || !result.value) return []
  const { cx, cy, side } = region.value
  const l = result.value.landmarks
  const pts = []
  for (let i = 0; i < 10; i += 2) pts.push({ x: ((l[i] - (cx - side / 2)) / side) * 100, y: ((l[i + 1] - (cy - side / 2)) / side) * 100 })
  return pts
})
const meshPath = computed(() => {
  const p = landmarks.value
  if (p.length < 5) return ''
  const [re, le, n, rm, lm] = p
  const s = (a) => `${a.x} ${a.y}`
  return `M${s(re)} L${s(le)} L${s(n)} Z M${s(re)} L${s(rm)} L${s(lm)} L${s(le)} M${s(n)} L${s(rm)} M${s(n)} L${s(lm)}`
})
const sparks = Array.from({ length: 18 }, (_, i) => ({ a: (i / 18) * 360, d: 70 + (i % 3) * 22, c: i % 2 ? '#5eead4' : '#a7f3d0' }))

async function save() {
  error.value = ''
  if (!file.value) return (error.value = 'Add a face photo first.')
  if (!name.value.trim()) { nameInput.value?.focus(); return (error.value = 'Enter the person\'s full name.') }
  phase.value = 'scanning'
  stageIdx.value = 0
  timer = setInterval(() => (stageIdx.value = Math.min(stageIdx.value + 1, STAGES.length - 1)), 700)
  const fd = new FormData()
  fd.append('name', name.value)
  fd.append('employee_code', code.value)
  fd.append('work_location', location.value)
  fd.append('file', file.value)
  const started = Date.now()
  try {
    const r = await api.form('/api/register', fd)
    await new Promise((ok) => setTimeout(ok, Math.max(0, 2200 - (Date.now() - started))))  // let the scan play
    result.value = r
    phase.value = 'done'
    version.value++
    await load()
  } catch (e) {
    error.value = e.message
    phase.value = 'failed'
  } finally {
    clearInterval(timer)
  }
}

function reset(keepName = false) {
  if (preview.value) URL.revokeObjectURL(preview.value)
  file.value = null
  preview.value = ''
  result.value = null
  phase.value = 'idle'
  error.value = ''
  if (!keepName) { name.value = ''; code.value = '' }
}
function addPhoto(p) {
  reset()
  name.value = p.name
  code.value = p.employee_code || ''
  location.value = p.work_location || 'inside'
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
async function remove(p) {
  if (!confirm(`Delete ${p.name} and all their attendance records?`)) return
  await api.del(`/api/people/${p.id}`)
  await load()
}

onMounted(() => load().catch((e) => (error.value = e.message)))
onBeforeUnmount(() => { clearInterval(timer); if (preview.value) URL.revokeObjectURL(preview.value) })
</script>

<template>
  <div class="page-title">
    <div><h1>Register people</h1><p class="muted">Create a secure face profile. One clear, front-facing photo of one person.</p></div>
  </div>

  <ol class="steps">
    <li :class="{ on: step >= 0, done: step > 0 }"><i>1</i><span>Face photo</span></li>
    <li :class="{ on: step >= 1, done: step > 1 }"><i>2</i><span>Details</span></li>
    <li :class="{ on: step >= 2, done: step > 2 }"><i>3</i><span>Face print</span></li>
  </ol>

  <section class="enroll">
    <!-- Capture -->
    <div class="panel capture">
      <div v-if="!preview" class="drop" :class="{ over: dragging }" @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="drop">
        <div class="pulse"><svg viewBox="0 0 24 24"><path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm0 2c-4 0-8 2-8 5v1h16v-1c0-3-4-5-8-5Z" /></svg></div>
        <b>Drop a face photo here</b>
        <span class="muted">JPG or PNG · face clearly visible · one person</span>
        <div class="row center">
          <label class="btn">Choose photo<input type="file" accept="image/*" hidden @change="pick" /></label>
          <label class="btn ghost">Take photo<input type="file" accept="image/*" capture="user" hidden @change="pick" /></label>
        </div>
      </div>

      <div v-else class="viewer" :class="phase">
        <div class="frame">
          <img :src="preview" :style="imgStyle" @load="onImg" alt="" />
          <div v-if="phase === 'scanning'" class="beam" />
          <svg v-if="phase === 'done'" class="mesh" viewBox="0 0 100 100" preserveAspectRatio="none">
            <path :d="meshPath" />
            <circle v-for="(p, i) in landmarks" :key="i" :cx="p.x" :cy="p.y" r="1.6" :style="{ animationDelay: 0.5 + i * 0.08 + 's' }" />
          </svg>
        </div>
        <svg class="orbit" viewBox="0 0 200 200">
          <circle cx="100" cy="100" r="96" class="o1" /><circle cx="100" cy="100" r="88" class="o2" />
        </svg>
        <div v-if="phase === 'done'" class="burst">
          <i v-for="(s, k) in sparks" :key="k" :style="{ '--a': s.a + 'deg', '--d': s.d + 'px', background: s.c }" />
        </div>
        <div v-if="phase === 'done'" class="tick"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="24" /><path d="M15 27l7 7 15-16" /></svg></div>
      </div>

      <div v-if="preview" class="status">
        <template v-if="phase === 'scanning'"><span class="spin" /> {{ STAGES[stageIdx] }}</template>
        <template v-else-if="phase === 'done'"><b class="ok">Face profile saved</b>
          <span class="muted">{{ result.name }} · {{ result.samples }} face sample{{ result.samples > 1 ? 's' : '' }}</span></template>
        <template v-else-if="phase === 'failed'"><b class="err">{{ error }}</b></template>
        <template v-else><span class="muted">Photo ready. Add details and save.</span></template>
      </div>
      <div v-if="preview && phase !== 'scanning'" class="row center">
        <label class="btn ghost small">Change photo<input type="file" accept="image/*" hidden @change="pick" /></label>
      </div>
    </div>

    <!-- Details -->
    <form class="panel details" @submit.prevent="save">
      <h3>Person details</h3>
      <label class="float"><input ref="nameInput" v-model="name" placeholder=" " maxlength="100" :disabled="phase === 'scanning'" /><span>Full name *</span></label>
      <label class="float"><input v-model="code" placeholder=" " maxlength="50" :disabled="phase === 'scanning'" /><span>Employee code</span></label>
      <div class="loc-pick" role="radiogroup" aria-label="Work location">
        <button v-for="(v, k) in LOCATION" :key="k" type="button" class="ghost" :class="{ on: location === k }"
                :disabled="phase === 'scanning'" @click="location = k">
          <b>{{ v.label }}</b><small>{{ v.hint }}</small>
        </button>
      </div>
      <p class="muted tip">Tip: register 2–3 photos per person (different days or lighting) using the same name. Recognition gets more reliable.</p>
      <template v-if="phase === 'done'">
        <button type="button" class="shine" @click="reset(true); phase = 'idle'">Add another photo of {{ result.name }}</button>
        <button type="button" class="ghost" @click="reset()">Register a new person</button>
      </template>
      <button v-else class="shine" :disabled="phase === 'scanning'">{{ phase === 'scanning' ? 'Creating face print…' : 'Save face profile' }}</button>
      <p v-if="error && phase !== 'failed'" class="err">{{ error }}</p>
    </form>
  </section>

  <BulkRegister @done="load(); version++" />

  <section class="panel">
    <div class="row between">
      <h3>Registered people <span class="count">{{ people.length }}</span></h3>
      <input v-model="search" class="search" placeholder="Search name or code…" />
    </div>
    <div class="row loc-bar">
      <div class="seg">
        <button :class="{ on: locFilter === 'all' }" @click="locFilter = 'all'">All</button>
        <button :class="{ on: locFilter === 'inside' }" @click="locFilter = 'inside'">Office ({{ officeCount }})</button>
        <button :class="{ on: locFilter === 'outside' }" @click="locFilter = 'outside'">Site ({{ people.length - officeCount }})</button>
      </div>
      <span class="grow" />
      <span class="muted">Set the {{ filtered.length }} shown to:</span>
      <button class="ghost small" :disabled="!filtered.length" @click="setShown('inside')">Office</button>
      <button class="ghost small" :disabled="!filtered.length" @click="setShown('outside')">Site</button>
    </div>
    <p v-if="!people.length" class="muted">No one registered yet.</p>
    <p v-else-if="!filtered.length" class="muted">No match for “{{ search }}”.</p>
    <transition-group name="card" tag="div" class="cards">
      <div v-for="(p, i) in filtered" :key="p.id" class="card" :style="{ '--i': Math.min(i, 20) }">
        <Avatar :id="p.id" :name="p.name" :has-photo="p.has_photo" :size="56" :version="version" />
        <div class="info">
          <b>{{ p.name }}</b>
          <span class="muted">{{ p.employee_code || 'No code' }}</span>
          <button class="loc-tag" :class="p.work_location" :title="'Click to switch. ' + LOCATION[p.work_location].hint"
                  @click="setLocation(p, p.work_location === 'inside' ? 'outside' : 'inside')">
            {{ LOCATION[p.work_location].label }}
          </button>
          <span class="samples"><i v-for="n in Math.min(p.samples, 5)" :key="n" /> {{ p.samples }} sample{{ p.samples > 1 ? 's' : '' }}</span>
        </div>
        <div class="acts">
          <button class="ghost small" title="Add another photo" @click="addPhoto(p)">+ Photo</button>
          <button class="danger small" title="Delete" @click="remove(p)">Delete</button>
        </div>
      </div>
    </transition-group>
  </section>
</template>

<style scoped>
.page-title h1 { font-size: clamp(20px, 3vw, 26px); margin: 0 0 4px; }
.page-title { margin-bottom: 14px; }
.steps { list-style: none; display: flex; gap: 8px; padding: 0; margin: 0 0 16px; }
.steps li { flex: 1; display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-radius: 12px; border: 1px solid var(--line); color: var(--muted); background: rgba(12,34,36,.6); transition: all .3s; position: relative; overflow: hidden; }
.steps li i { width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center; font-style: normal; font-weight: 700; font-size: 13px; border: 1px solid var(--line); transition: all .3s; flex: none; }
.steps li.on { color: var(--text); border-color: #1f6f6a; }
.steps li.on i { background: #134e4a; color: #5eead4; border-color: #2dd4bf; }
.steps li.done i { background: #2dd4bf; color: #042f2e; }
.steps li.done::after { content: ''; position: absolute; left: 0; bottom: 0; height: 2px; width: 100%; background: #2dd4bf; animation: fill .5s ease-out; }
@keyframes fill { from { width: 0; } }

.enroll { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 16px; }
.capture { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px; min-height: 420px; }
.drop { width: 100%; flex: 1; border: 2px dashed #1f5654; border-radius: 16px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 28px 16px; text-align: center; transition: all .25s;
  background: radial-gradient(circle at 50% 35%, rgba(45,212,191,.08), transparent 60%); }
.drop.over { border-color: #2dd4bf; background: rgba(45,212,191,.08); transform: scale(1.01); }
.pulse { width: 88px; height: 88px; border-radius: 50%; display: grid; place-items: center; background: #0b2f2e; position: relative; margin-bottom: 6px; }
.pulse::before, .pulse::after { content: ''; position: absolute; inset: 0; border-radius: 50%; border: 2px solid #2dd4bf; animation: ripple 2.4s ease-out infinite; }
.pulse::after { animation-delay: 1.2s; }
.pulse svg { width: 44px; fill: #5eead4; }
@keyframes ripple { from { transform: scale(1); opacity: .8; } to { transform: scale(1.8); opacity: 0; } }
.row.center { justify-content: center; } .row.between { justify-content: space-between; }
.btn { display: inline-block; background: linear-gradient(180deg, #5eead4, #14b8a6); color: #042f2e; border-radius: 10px; padding: 9px 16px; font-weight: 600; cursor: pointer; }
.btn.ghost { background: transparent; color: var(--text); border: 1px solid var(--line); }
.small { padding: 6px 11px; font-size: 13px; }

.viewer { position: relative; width: min(300px, 78vw); aspect-ratio: 1; display: grid; place-items: center; }
.frame { position: absolute; inset: 14px; border-radius: 50%; overflow: hidden; background: #000; box-shadow: 0 0 0 3px #0b2f2e, 0 0 40px rgba(45,212,191,.25); }
.frame img { position: absolute; max-width: none; transition: all 1s cubic-bezier(.6, 0, .2, 1); }
.scanning .frame img { filter: saturate(1.2) brightness(.85); }
.beam { position: absolute; left: 0; right: 0; height: 30%; background: linear-gradient(180deg, transparent, rgba(94,234,212,.55)); border-bottom: 2px solid #5eead4; box-shadow: 0 6px 18px #2dd4bf; animation: beam 1.5s ease-in-out infinite alternate; }
@keyframes beam { from { top: -30%; } to { top: 100%; } }
.orbit { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.orbit circle { fill: none; transform-origin: 100px 100px; }
.o1 { stroke: #2dd4bf; stroke-width: 2; stroke-dasharray: 90 40 20 40; stroke-linecap: round; animation: spin 6s linear infinite; opacity: .7; }
.o2 { stroke: #14b8a6; stroke-width: 1; stroke-dasharray: 3 7; animation: spin 14s linear infinite reverse; opacity: .7; }
.scanning .o1 { animation-duration: 1.2s; opacity: 1; filter: drop-shadow(0 0 6px #2dd4bf); }
.done .o1 { stroke: #22c55e; animation-duration: 10s; }
@keyframes spin { to { transform: rotate(360deg); } }
.mesh { position: absolute; inset: 0; width: 100%; height: 100%; }
.mesh path { fill: none; stroke: #5eead4; stroke-width: .5; stroke-dasharray: 300; stroke-dashoffset: 300; animation: draw 1.2s .6s ease-out forwards; vector-effect: non-scaling-stroke; }
.mesh circle { fill: #ccfbf1; filter: drop-shadow(0 0 2px #2dd4bf); opacity: 0; animation: popin .3s ease-out forwards; }
@keyframes draw { to { stroke-dashoffset: 0; } }
@keyframes popin { from { opacity: 0; r: 0; } to { opacity: 1; } }
.tick { position: absolute; right: 10px; bottom: 10px; width: 56px; animation: bounce .5s 1.3s cubic-bezier(.3, 1.6, .5, 1) both; }
.tick circle { fill: #052e1a; stroke: #22c55e; stroke-width: 3; } .tick path { fill: none; stroke: #4ade80; stroke-width: 5; stroke-linecap: round; stroke-linejoin: round; stroke-dasharray: 36; stroke-dashoffset: 36; animation: draw .4s 1.6s forwards; }
@keyframes bounce { from { transform: scale(0); } }
.burst { position: absolute; left: 50%; top: 50%; }
.burst i { position: absolute; width: 7px; height: 7px; border-radius: 2px; opacity: 0; animation: spark .9s 1.3s ease-out forwards; }
@keyframes spark { 0% { opacity: 1; transform: rotate(var(--a)) translateX(40px) scale(1); } 100% { opacity: 0; transform: rotate(var(--a)) translateX(calc(var(--d) + 60px)) scale(.3); } }
.status { min-height: 44px; display: flex; flex-direction: column; align-items: center; gap: 2px; text-align: center; }
.spin { display: inline-block; width: 14px; height: 14px; border: 2px solid #2dd4bf; border-right-color: transparent; border-radius: 50%; animation: spin .7s linear infinite; vertical-align: -2px; margin-right: 6px; }

.details { display: flex; flex-direction: column; gap: 14px; }
.float { position: relative; display: block; }
.float input { width: 100%; padding: 20px 14px 8px; font-size: 15px; border-radius: 12px; }
.float span { position: absolute; left: 14px; top: 14px; color: var(--muted); pointer-events: none; transition: all .18s ease; }
.float input:focus + span, .float input:not(:placeholder-shown) + span { top: 5px; font-size: 11px; color: #5eead4; letter-spacing: .5px; }
.tip { font-size: 13px; margin: 0; padding: 10px 12px; border-radius: 10px; background: rgba(45,212,191,.06); border: 1px solid #154040; }
.shine { position: relative; overflow: hidden; padding: 13px; font-size: 15px; border-radius: 12px; box-shadow: 0 8px 24px rgba(20,184,166,.3); }
.shine::after { content: ''; position: absolute; top: 0; left: -60%; width: 40%; height: 100%; background: linear-gradient(90deg, transparent, rgba(255,255,255,.45), transparent); transform: skewX(-20deg); animation: shine 2.8s ease-in-out infinite; }
@keyframes shine { 60%, 100% { left: 130%; } }

.count { display: inline-block; min-width: 26px; padding: 1px 8px; margin-left: 6px; border-radius: 999px; background: #134e4a; color: #99f6e4; font-size: 13px; text-align: center; }
.search { min-width: 220px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; margin-top: 12px; }
.card { display: flex; align-items: center; gap: 12px; padding: 12px; border-radius: 14px; border: 1px solid var(--line); background: rgba(6,24,26,.7);
  transition: transform .2s, border-color .2s, box-shadow .2s; animation: rise .45s calc(var(--i) * 45ms) ease-out both; }
.card:hover { transform: translateY(-3px); border-color: #1f6f6a; box-shadow: 0 10px 24px rgba(0,0,0,.3), 0 0 0 1px rgba(45,212,191,.15); }
.info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.info b { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.info .muted { font-size: 13px; }
.samples { font-size: 12px; color: #5eaaa3; display: flex; align-items: center; gap: 3px; }
.samples i { width: 6px; height: 6px; border-radius: 50%; background: #2dd4bf; }
.acts { display: flex; flex-direction: column; gap: 6px; }
.loc-pick { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 4px 0; }
.loc-pick button { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; text-align: left; padding: 8px 10px; }
.loc-pick button small { color: var(--muted); font-weight: 400; font-size: 11px; }
.loc-pick button.on { border-color: var(--acc); background: rgba(45,212,191,.12); color: #5eead4; }
.loc-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 8px 0 12px; }
.loc-bar .grow { flex: 1; }
.seg { display: inline-flex; padding: 3px; border-radius: 12px; border: 1px solid var(--line); background: #071a1c; }
.seg button { background: transparent; color: var(--muted); padding: 6px 12px; border-radius: 9px; }
.seg button.on { background: linear-gradient(180deg, #5eead4, #14b8a6); color: #042f2e; }
.seg { display: inline-flex; padding: 3px; border-radius: 12px; border: 1px solid var(--line); background: #071a1c; }
.seg button { background: transparent; color: var(--muted); padding: 6px 12px; border-radius: 9px; }
.seg button.on { background: linear-gradient(180deg, #5eead4, #14b8a6); color: #042f2e; }
.loc-tag { align-self: flex-start; padding: 1px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 0; cursor: pointer; }
.loc-tag.inside { background: #1e3a5f; color: #93c5fd; }
.loc-tag.outside { background: #713f12; color: #fde68a; }
.card-leave-active { transition: all .3s; } .card-leave-to { opacity: 0; transform: scale(.9); }
@keyframes rise { from { opacity: 0; transform: translateY(14px); } }

@media (max-width: 900px) { .enroll { grid-template-columns: 1fr; } .capture { min-height: 340px; } }
@media (max-width: 640px) {
  .steps li { padding: 8px; gap: 6px; font-size: 12px; } .steps li span { white-space: nowrap; }
  .search { min-width: 0; width: 100%; }
  .cards { grid-template-columns: 1fr; }
  .acts { flex-direction: row; }
  .card { flex-wrap: wrap; } .acts { width: 100%; justify-content: flex-end; }
}
</style>
