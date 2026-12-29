<script setup>
// Register HSE workers' faces (HSE's own list, separate from Rehnuma), and manage them.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api'
import { ask } from '../../dialog'
import { ITEMS, region, when } from './hse'

const FACE_AT = 0.3          // seconds after saving: the face is drawn
const GEAR_AT = 1.1          // ... then one gear item every GEAR_STEP seconds
const GEAR_STEP = 0.75
function brackets(f) {        // target-lock corners on the face
  const [x1, y1, x2, y2] = f, k = (x2 - x1) * 0.28
  return `M${x1} ${y1 + k}V${y1}H${x1 + k}M${x2 - k} ${y1}H${x2}V${y1 + k}M${x2} ${y2 - k}V${y2}H${x2 - k}M${x1 + k} ${y2}H${x1}V${y2 - k}`
}

const file = ref(null)
const preview = ref('')
const phase = ref('')            // '' | scanning | done | failed
const result = ref(null)
const error = ref('')
const dragging = ref(false)
const form = ref({ name: '', employee_id: '', phone: '' })
const nameInput = ref(null)
const addTo = ref(null)          // a worker getting one more face photo

const list = ref(null)
const q = ref('')
const thumbs = ref({})
const editing = ref(null)
let timer

function setFile(f) {
  if (!f || !f.type.startsWith('image/')) { error.value = 'Choose a photo (JPG or PNG).'; phase.value = 'failed'; return }
  if (preview.value) URL.revokeObjectURL(preview.value)
  file.value = f
  preview.value = URL.createObjectURL(f)
  phase.value = ''
  error.value = ''
  if (!addTo.value) nextTick(() => nameInput.value?.focus())
}
const pick = (e) => { setFile(e.target.files[0]); e.target.value = '' }
const drop = (e) => { dragging.value = false; setFile(e.dataTransfer.files[0]) }
function reset() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  file.value = null; preview.value = ''; phase.value = ''; result.value = null; addTo.value = null
  form.value = { name: '', employee_id: '', phone: '' }
}
async function save() {
  if (!file.value) { error.value = 'Add a face photo first.'; phase.value = 'failed'; return }
  phase.value = 'scanning'
  try {
    const fd = new FormData()
    const w = addTo.value
    fd.append('name', w ? w.name : form.value.name.trim())
    fd.append('employee_id', w ? (w.employee_id || '') : form.value.employee_id.trim())
    fd.append('phone', w ? (w.phone || '') : form.value.phone.trim())
    if (w) fd.append('worker_id', w.id)
    fd.append('file', file.value)
    const [r] = await Promise.all([api.form('/api/hse/workers', fd), new Promise((res) => setTimeout(res, 1200))])
    result.value = r
    phase.value = 'done'
    delete thumbs.value[r.id]
    load()
  } catch (e) { error.value = e.message; phase.value = 'failed' }
}
function moreFor(w) {
  reset()
  addTo.value = w
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

async function load() {
  try { list.value = await api.get('/api/hse/workers') } catch (e) { error.value = e.message }
  if (list.value?.job.running) { clearTimeout(timer); timer = setTimeout(load, 2000) }
}
onMounted(load)
onBeforeUnmount(() => { clearTimeout(timer); Object.values(thumbs.value).forEach((u) => u && URL.revokeObjectURL(u)); if (preview.value) URL.revokeObjectURL(preview.value) })
async function thumb(w) {
  if (thumbs.value[w.id] !== undefined) return
  thumbs.value[w.id] = ''
  try { thumbs.value[w.id] = URL.createObjectURL(await api.blob(`/api/hse/workers/${w.id}/photo`)) } catch { /* none */ }
}
async function importAll() {
  try { await api.json('/api/hse/workers/import', {}); load() } catch (e) { error.value = e.message }
}
async function saveEdit() {
  try { await api.put(`/api/hse/workers/${editing.value.id}`, editing.value); editing.value = null; load() } catch (e) { error.value = e.message }
}
async function remove(w) {
  if (!(await ask({ title: `Remove ${w.name}?`, message: 'Their face is removed from HSE AI. Their past results stay, as Unknown.', ok: 'Remove', danger: true }))) return
  await api.del(`/api/hse/workers/${w.id}`); load()
}
const shown = computed(() => {
  const s = q.value.trim().toLowerCase()
  const items = list.value?.items || []
  return s ? items.filter((w) => w.name.toLowerCase().includes(s) || (w.employee_id || '').includes(s)) : items
})
const step = computed(() => (phase.value === 'done' ? 3 : phase.value === 'scanning' ? 2 : preview.value ? 1 : 0))
</script>

<template>
  <div>
    <div class="page-head">
      <div><h1>Register workers</h1><p class="muted">HSE AI's own worker list: one clear, front-facing photo of one worker. Separate from Rehnuma.</p></div>
    </div>

    <ol class="steps">
      <li :class="{ on: step >= 0, done: step > 0 }"><i>1</i><span>Face photo</span></li>
      <li :class="{ on: step >= 1, done: step > 1 }"><i>2</i><span>Details</span></li>
      <li :class="{ on: step >= 2, done: step > 2 }"><i>3</i><span>Saved</span></li>
    </ol>

    <section class="enroll">
      <div class="panel capture">
        <div v-if="!preview" class="drop" :class="{ over: dragging }" @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="drop">
          <div class="pulse"><svg viewBox="0 0 24 24"><path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm0 2c-4 0-8 2-8 5v1h16v-1c0-3-4-5-8-5Z" /></svg></div>
          <b>{{ addTo ? `Another photo of ${addTo.name}` : 'Drop a face photo here' }}</b>
          <span class="muted">JPG or PNG · face clearly visible · one person</span>
          <div class="row center">
            <label class="btn">Choose photo<input type="file" accept="image/*" hidden @change="pick" /></label>
            <label class="btn ghost">Take photo<input type="file" accept="image/*" capture="user" hidden @change="pick" /></label>
          </div>
        </div>
        <div v-else class="viewer" :class="phase">
          <div class="frame">
            <img :src="preview" alt="" />
            <div class="scanlines" />
            <div v-if="phase === 'scanning'" class="sweep" />
            <div v-if="phase === 'scanning'" class="beam" />
            <svg v-if="phase === 'done' && result" class="reveal" :viewBox="`0 0 ${result.width} ${result.height}`" preserveAspectRatio="xMidYMid meet">
              <g class="lock" :style="{ animationDelay: FACE_AT + 's' }">
                <circle :cx="(result.face[0] + result.face[2]) / 2" :cy="(result.face[1] + result.face[3]) / 2" :r="(result.face[2] - result.face[0]) * 0.85" class="ring" />
                <path :d="brackets(result.face)" class="brk" />
              </g>
              <template v-if="result.gear">
                <rect v-for="([k], i) in ITEMS" :key="k" class="gear" :class="result.gear.ppe[k] ? 'yes' : 'no'" pathLength="100"
                      v-bind="region(result.gear.box, k)" rx="8"
                      :style="{ animationDelay: GEAR_AT + i * GEAR_STEP + 's' }" />
              </template>
            </svg>
          </div>
          <svg class="orbit" viewBox="0 0 200 200"><circle cx="100" cy="100" r="96" class="o1" /><circle cx="100" cy="100" r="88" class="o2" />
            <circle cx="100" cy="100" r="99" class="o3" /><path d="M100 0v9M100 191v9M0 100h9M191 100h9" class="oticks" /></svg>
          <div v-if="phase === 'done'" class="tick" :style="{ animationDelay: (result?.gear ? GEAR_AT + 4 * GEAR_STEP : GEAR_AT) + 's' }"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="24" /><path d="M15 27l7 7 15-16" /></svg></div>
        </div>
        <div v-if="preview" class="status">
          <template v-if="phase === 'scanning'"><span class="hud">SCANNING FACE · CHECKING GEAR</span></template>
          <template v-else-if="phase === 'done'"><span class="hud done" :style="{ animationDelay: FACE_AT + 0.4 + 's' }">{{ result.new ? 'SUBJECT ENROLLED' : 'FACE PRINT ADDED' }}</span>
            <b class="ok">{{ result.new ? 'Worker registered' : 'Face photo added' }}</b>
            <span class="muted">{{ result.name }} · {{ result.samples }} face photo{{ result.samples > 1 ? 's' : '' }}</span>
            <div class="found">
              <span class="pill yes" :style="{ animationDelay: FACE_AT + 's' }">🙂 Face</span>
              <template v-if="result.gear">
                <span v-for="([k, label, ico], i) in ITEMS" :key="k" class="pill" :class="result.gear.ppe[k] ? 'yes' : 'no'"
                      :style="{ animationDelay: GEAR_AT + i * GEAR_STEP + 's' }">{{ ico }} {{ label }} {{ result.gear.ppe[k] ? '✓' : '✗' }}</span>
              </template>
              <span v-else class="muted small nogear" :style="{ animationDelay: GEAR_AT + 's' }">Whole body not in the photo: gear not checked</span>
            </div></template>
          <template v-else-if="phase === 'failed'"><b class="err">{{ error }}</b></template>
          <template v-else><span class="muted">{{ addTo ? 'Photo ready. Press Save.' : 'Photo ready. Add the details and save.' }}</span></template>
        </div>
        <div v-if="preview && phase !== 'scanning'" class="row center">
          <label class="btn ghost small">Change photo<input type="file" accept="image/*" hidden @change="pick" /></label>
        </div>
      </div>

      <form class="panel details" @submit.prevent="phase === 'done' ? reset() : save()">
        <template v-if="addTo">
          <h3>Add a face photo</h3>
          <p class="muted">For <b>{{ addTo.name }}</b><span v-if="addTo.employee_id"> · {{ addTo.employee_id }}</span>. More photos (other days, light, with helmet) make recognition more reliable.</p>
        </template>
        <template v-else>
          <h3>Worker details</h3>
          <label class="float"><input ref="nameInput" v-model="form.name" placeholder=" " maxlength="100" :disabled="phase === 'scanning'" /><span>Full name *</span></label>
          <label class="float"><input v-model="form.employee_id" placeholder=" " maxlength="30" :disabled="phase === 'scanning'" /><span>Employee ID</span></label>
          <label class="float"><input v-model="form.phone" placeholder=" " maxlength="20" :disabled="phase === 'scanning'" /><span>Phone (optional)</span></label>
          <p class="muted tip">The same employee ID adds the photo to that worker instead of creating a new one.</p>
        </template>
        <div class="row">
          <button v-if="phase === 'done'" type="submit">Register another</button>
          <button v-else type="submit" :disabled="phase === 'scanning' || !preview || (!addTo && form.name.trim().length < 2)">Save</button>
          <button type="button" class="ghost" @click="reset">Clear</button>
        </div>
      </form>
    </section>

    <div class="panel">
      <div class="row">
        <h3 style="margin: 0">{{ list?.items.length || 0 }} workers</h3>
        <span class="grow" />
        <input v-model="q" placeholder="Search name or ID" />
        <button v-if="list" class="ghost" :disabled="list.job.running" :title="list.user_data" @click="importAll">
          {{ list.job.running ? `Importing ${list.job.done}/${list.job.total}…` : `Import from user-data (${list.user_data_files})` }}</button>
      </div>
      <p v-if="list && !list.job.running && list.job.total" class="muted small">Last import: {{ list.job.added }} added or updated<span v-if="list.job.no_face.length">; no single clear face in {{ list.job.no_face.join(', ') }}</span>.</p>
      <div class="cards">
        <div v-for="w in shown" :key="w.id" class="wcard" @vue:mounted="thumb(w)">
          <img v-if="thumbs[w.id]" :src="thumbs[w.id]" alt="" />
          <div v-else class="ph">{{ w.name.slice(0, 1) }}</div>
          <div v-if="editing?.id === w.id" class="info edit">
            <input v-model="editing.name" placeholder="Name" />
            <input v-model="editing.employee_id" placeholder="Employee ID" />
            <div class="row"><button class="tiny" @click="saveEdit">Save</button><button class="ghost tiny" @click="editing = null">Cancel</button></div>
          </div>
          <div v-else class="info">
            <b>{{ w.name }}</b>
            <small class="muted">{{ w.employee_id || 'no ID' }} · {{ w.samples }} face photo{{ w.samples === 1 ? '' : 's' }}</small>
            <small class="muted">{{ w.photos ? `Seen in ${w.photos} photos · last ${when(w.last_seen)}` : 'Not seen yet' }}</small>
            <div class="acts">
              <button class="ghost tiny" @click="moreFor(w)">+ Photo</button>
              <button class="ghost tiny" @click="editing = { id: w.id, name: w.name, employee_id: w.employee_id || '', phone: w.phone || '' }">Edit</button>
              <button class="danger tiny" @click="remove(w)">Remove</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page-head h1 { margin: 0; } .page-head p { margin: 4px 0 14px; }
.steps { display: flex; gap: 0; list-style: none; padding: 0; margin: 0 0 16px; }
.steps li { flex: 1; display: flex; align-items: center; gap: 8px; padding: 10px 12px; color: var(--muted); position: relative; border-bottom: 2px solid var(--line); }
.steps li i { font-style: normal; width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; border: 1px solid var(--line); font-size: 12px; }
.steps li.on { color: var(--text); } .steps li.on i { border-color: #fbbf24; color: #fbbf24; }
.steps li.done i { background: #fbbf24; color: #3b1d00; }
.steps li.done::after { content: ''; position: absolute; left: 0; bottom: -2px; height: 2px; width: 100%; background: #fbbf24; animation: fill .5s ease-out; }
@keyframes fill { from { width: 0; } }
.enroll { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 16px; }
@media (max-width: 900px) { .enroll { grid-template-columns: 1fr; } }
.capture { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px; min-height: 400px; }
.drop { width: 100%; flex: 1; border: 2px dashed #6b4e16; border-radius: 16px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 28px 16px; text-align: center;
  background: radial-gradient(circle at 50% 35%, rgba(251,191,36,.08), transparent 60%); transition: all .25s; }
.drop.over { border-color: #fbbf24; transform: scale(1.01); }
.pulse { width: 88px; height: 88px; border-radius: 50%; display: grid; place-items: center; background: #2a1d05; position: relative; }
.pulse::before, .pulse::after { content: ''; position: absolute; inset: 0; border-radius: 50%; border: 2px solid #fbbf24; animation: ripple 2.4s ease-out infinite; }
.pulse::after { animation-delay: 1.2s; }
.pulse svg { width: 44px; fill: #fcd34d; }
@keyframes ripple { from { transform: scale(1); opacity: .8; } to { transform: scale(1.8); opacity: 0; } }
.row.center { justify-content: center; }
.grow { flex: 1; }
.btn { display: inline-block; background: linear-gradient(180deg, #fcd34d, #f59e0b); color: #3b1d00; border-radius: 10px; padding: 9px 16px; font-weight: 600; cursor: pointer; }
.btn.ghost { background: transparent; color: var(--text); border: 1px solid var(--line); }
.small { padding: 6px 11px; font-size: 13px; }
.viewer { position: relative; width: min(300px, 78vw); aspect-ratio: 1; display: grid; place-items: center; }
.frame { position: absolute; inset: 14px; border-radius: 50%; overflow: hidden; background: #000; box-shadow: 0 0 0 3px #000, 0 0 0 4px #d4af37, 0 0 40px rgba(212,175,55,.3); }
.frame img { width: 100%; height: 100%; object-fit: contain; }
.reveal { position: absolute; inset: 0; width: 100%; height: 100%; }
.reveal rect, .reveal circle, .reveal path { fill: transparent; stroke-width: 3; vector-effect: non-scaling-stroke; stroke-dasharray: 100; stroke-dashoffset: 100; opacity: 0;
  animation: outline .55s ease-out forwards; }
.reveal .lock { transform-box: fill-box; transform-origin: center; opacity: 0; animation: lockon .55s cubic-bezier(.2, .9, .3, 1.15) forwards; }
.reveal .lock circle, .reveal .lock path { stroke: #f5d76e; filter: drop-shadow(0 0 4px #d4af37); stroke-dasharray: none; opacity: 1; animation: none; }
.reveal .lock .ring { stroke-width: 1.5; stroke-dasharray: 6 4; }
.reveal .lock .brk { stroke-width: 3; }
@keyframes lockon { 0% { opacity: 0; transform: scale(3.2) rotate(120deg); } 60% { opacity: 1; } 80% { transform: scale(.92) rotate(-4deg); } 100% { opacity: 1; transform: scale(1) rotate(0); } }
.scanlines { position: absolute; inset: 0; pointer-events: none; background: repeating-linear-gradient(0deg, rgba(0,0,0,.25) 0 1px, transparent 1px 3px); }
.sweep { position: absolute; inset: 0; border-radius: 50%; background: conic-gradient(from 0deg, rgba(212,175,55,.5), rgba(212,175,55,0) 25%, transparent); animation: spin 1.6s linear infinite; }
.o3 { stroke: #e11d48; stroke-width: 1; stroke-dasharray: 40 160; animation: spin 2.4s linear infinite; opacity: 0; }
.scanning .o3 { opacity: .9; }
.oticks { stroke: #d4af37; stroke-width: 2; }
.hud { font: 700 12px/1.6 Consolas, "Courier New", monospace; letter-spacing: .25em; color: #f5d76e; white-space: nowrap; overflow: hidden; display: inline-block;
  border-right: 2px solid #d4af37; padding-right: 4px; animation: typing 1.2s steps(30) both, caret .5s step-end infinite; }
.hud.done { max-width: 0; animation: typing 1s steps(18) forwards, caret .5s step-end infinite; text-shadow: 0 0 8px #d4af37; }
@keyframes typing { from { max-width: 0; } to { max-width: 100%; } }
@keyframes caret { 50% { border-color: transparent; } }
.reveal .gear.yes { stroke: #f5d76e; filter: drop-shadow(0 0 3px #d4af37); } .reveal .gear.no { stroke: #ff3b5c; filter: drop-shadow(0 0 3px #e11d48); }
@keyframes outline { 0% { opacity: 1; stroke-dashoffset: 100; fill: transparent; } 70% { stroke-dashoffset: 0; }
  100% { opacity: 1; stroke-dashoffset: 0; fill: rgba(255,255,255,.06); } }
.found { display: flex; flex-wrap: wrap; justify-content: center; gap: 6px; margin-top: 8px; max-width: 420px; }
.pill { padding: 4px 10px; border-radius: 999px; font-size: 12px; border: 1px solid; opacity: 0; animation: pop .35s cubic-bezier(.3, 1.6, .5, 1) forwards; }
.pill.yes { background: #1c1606; color: #f5d76e; border-color: #d4af37; }
.pill.no { background: #2a0610; color: #ff8fa3; border-color: #e11d48; }
.nogear { opacity: 0; animation: pop .35s forwards; }
@keyframes pop { from { opacity: 0; transform: scale(.6); } to { opacity: 1; transform: scale(1); } }
.scanning .frame img { filter: brightness(.55) contrast(1.15) sepia(.5) saturate(1.4) hue-rotate(-12deg); }
.beam { position: absolute; left: 0; right: 0; height: 30%; background: linear-gradient(180deg, transparent, rgba(251,191,36,.55)); border-bottom: 2px solid #fbbf24; animation: beam 1.4s ease-in-out infinite alternate; }
@keyframes beam { from { top: -30%; } to { top: 100%; } }
.orbit { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.orbit circle { fill: none; transform-origin: 100px 100px; }
.o1 { stroke: #d4af37; stroke-width: 2; stroke-dasharray: 90 40 20 40; stroke-linecap: round; animation: spin 6s linear infinite; opacity: .7; }
.o2 { stroke: #f59e0b; stroke-width: 1; stroke-dasharray: 3 7; animation: spin 14s linear infinite reverse; opacity: .7; }
.scanning .o1 { animation-duration: 1.2s; opacity: 1; }
.done .o1 { stroke: #22c55e; animation-duration: 10s; }
@keyframes spin { to { transform: rotate(360deg); } }
.tick { position: absolute; right: 10px; bottom: 10px; width: 56px; animation: bounce .5s cubic-bezier(.3, 1.6, .5, 1) both; }
.tick circle { fill: #052e1a; stroke: #22c55e; stroke-width: 3; } .tick path { fill: none; stroke: #4ade80; stroke-width: 5; stroke-linecap: round; stroke-linejoin: round; stroke-dasharray: 36; stroke-dashoffset: 36; animation: draw .4s .3s forwards; }
.tick path { animation-delay: inherit; }
@keyframes draw { to { stroke-dashoffset: 0; } }
@keyframes bounce { from { transform: scale(0); } }
.status { min-height: 44px; display: flex; flex-direction: column; align-items: center; gap: 2px; text-align: center; }
.spin { display: inline-block; width: 14px; height: 14px; border: 2px solid #fbbf24; border-right-color: transparent; border-radius: 50%; animation: spin .7s linear infinite; vertical-align: -2px; margin-right: 6px; }
.details { display: flex; flex-direction: column; gap: 14px; }
.details h3 { margin: 0; }
.float { position: relative; display: block; }
.float input { width: 100%; padding: 20px 14px 8px; font-size: 15px; border-radius: 12px; }
.float span { position: absolute; left: 14px; top: 14px; color: var(--muted); pointer-events: none; transition: all .18s ease; }
.float input:focus + span, .float input:not(:placeholder-shown) + span { top: 5px; font-size: 11px; color: #fcd34d; letter-spacing: .5px; }
.tip { font-size: 13px; margin: 0; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 10px; margin-top: 12px; }
.wcard { display: flex; gap: 12px; align-items: flex-start; border: 1px solid var(--line); border-radius: 14px; padding: 10px; transition: border-color .2s; }
.wcard:hover { border-color: #6b4e16; }
.wcard img, .ph { width: 60px; height: 60px; border-radius: 12px; object-fit: cover; flex: none; }
.ph { display: grid; place-items: center; background: #2a1d05; color: #fcd34d; font-weight: 700; font-size: 22px; }
.info { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.info b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.info.edit input { padding: 6px 8px; margin-bottom: 4px; }
.acts { display: flex; gap: 6px; margin-top: 6px; flex-wrap: wrap; }
button.tiny { padding: 4px 9px; font-size: 12px; }
.small { font-size: 13px; }
</style>
