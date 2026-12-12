<script setup>
import { ref, computed, onBeforeUnmount } from 'vue'
import { api } from '../api'
import BioScanner from '../components/BioScanner.vue'

const PPE = [
  { key: 'helmet', label: 'Helmet', at: 4 },
  { key: 'safety_jacket', label: 'Safety jacket', at: 38 },
  { key: 'blue_shirt', label: 'Blue shirt', at: 50 },
  { key: 'safety_shoes', label: 'Safety shoes', at: 94 },
]
// Items the person's site does not require are shown greyed ("optional") and do not affect "PPE complete".
const optional = (p, key) => Array.isArray(p.ppe_required) && !p.ppe_required.includes(key)
const STAGES = ['Detecting faces…', 'Matching faces with registered people…', 'Scanning PPE: helmet, jacket, shirt, shoes…', 'Finalising…']

const file = ref(null)
const imgUrl = ref('')
const result = ref(null)
const busy = ref(false)
const stage = ref(0)
const error = ref('')
// The frame is sized from the image's own aspect ratio so overlay % coordinates line up exactly.
const ratio = ref(1)
const frameStyle = computed(() => ({ aspectRatio: String(ratio.value), width: `min(100%, calc(75vh * ${ratio.value}))` }))
const finishing = ref(false)
const doneText = ref('')
let timer = null

function pick(e) {
  file.value = e.target.files[0] || null
  if (imgUrl.value) URL.revokeObjectURL(imgUrl.value)
  imgUrl.value = file.value ? URL.createObjectURL(file.value) : ''
  result.value = null
  error.value = ''
}

async function run(mark) {
  if (!file.value) return
  error.value = ''
  result.value = null
  busy.value = true
  stage.value = 0
  timer = setInterval(() => (stage.value = Math.min(stage.value + 1, STAGES.length - 1)), 1400)
  const fd = new FormData()
  fd.append('file', file.value)
  fd.append('mark_attendance', mark ? 'true' : 'false')
  let r = null
  try {
    r = await api.form('/api/analyze', fd)
  } catch (e) {
    error.value = e.message
  }
  clearInterval(timer)
  if (r) {
    const known = r.faces.filter((f) => f.known).length
    doneText.value = !r.faces.length ? 'No face detected' : known ? `Verified ${known} of ${r.faces.length} face${r.faces.length > 1 ? 's' : ''}` : 'Face not registered'
    finishing.value = true
    await new Promise((ok) => setTimeout(ok, 1100))
    finishing.value = false
  }
  result.value = r
  busy.value = false
}
onBeforeUnmount(() => clearInterval(timer))

const pct = (v, total) => (v / total) * 100 + '%'
function boxStyle(b) {
  const r = result.value
  return { left: pct(b[0], r.width), top: pct(b[1], r.height), width: pct(b[2] - b[0], r.width), height: pct(b[3] - b[1], r.height) }
}
const marked = computed(() => result.value?.attendance || [])
const ACTION = { check_in: 'Checked in ', check_out: 'Checked out ', already: 'Already checked in ' }
const actionText = (a) => (ACTION[a.action] || (a.newly_marked ? 'Marked present ' : 'Already marked ')) +
  (a.action === 'check_out' ? a.check_out : a.check_in).slice(11, 16)

// Correct wrong PPE answers and save them so the checks can learn (Settings > PPE training).
const fixing = ref(false)
const fixes = ref([])
const fixMsg = ref('')
function startFix() {
  fixes.value = result.value.people.map((p) => ({ ...p.ppe }))
  fixing.value = true
  fixMsg.value = ''
}
const changed = computed(() => fixes.value.reduce((n, f, i) =>
  n + PPE.filter((c) => f[c.key] !== result.value.people[i].ppe[c.key]).length, 0))
async function saveFix() {
  const fd = new FormData()
  fd.append('file', file.value)
  fd.append('labels', JSON.stringify(result.value.people.map((p, i) => ({ box: p.box, predicted: p.ppe, correct: fixes.value[i] }))))
  try {
    await api.form('/api/training/feedback', fd)
    fixMsg.value = 'Saved. Thank you: train the checks in Settings > PPE training once you have enough.'
    result.value.people.forEach((p, i) => { p.ppe = { ...fixes.value[i] }; p.compliant = Object.values(p.ppe).every(Boolean) })
    fixing.value = false
  } catch (e) { fixMsg.value = e.message }
}
</script>

<template>
  <div class="panel">
    <h2>Detect &amp; mark attendance</h2>
    <p class="muted">Upload one image with one or many people. Everyone is identified and checked for PPE.</p>
    

    <div class="row controls">
      <label class="pickbtn">{{ file ? file.name : 'Choose or capture photo' }}<input type="file" accept="image/*" hidden @change="pick" /></label>
      <button :disabled="!file || busy" @click="run(false)">Analyze only</button>
      <button :disabled="!file || busy" @click="run(true)">Analyze &amp; mark attendance</button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
  </div>

  <div v-if="imgUrl" class="layout">
    <div class="stage" :class="{ scanning: busy }" :style="frameStyle">
      <img :src="imgUrl" @load="ratio = $event.target.naturalWidth / $event.target.naturalHeight" />

      <!-- AI processing animation -->
      <BioScanner v-if="busy" :stage="finishing ? doneText : STAGES[stage]" :done="finishing" />

      <!-- results -->
      <template v-if="result && !busy">
        <div v-for="(p, i) in result.people" :key="'p' + i" class="pbox reveal" :class="p.compliant ? 'good' : 'bad'"
             :style="{ ...boxStyle(p.box), animationDelay: i * 120 + 'ms' }">
          <span class="name" :class="{ known: p.known }">{{ p.name || 'Person ' + (i + 1) }}</span>
          <span v-for="c in PPE" :key="c.key" class="chip" :class="[p.ppe[c.key] ? 'ok' : 'no', { opt: optional(p, c.key) }]" :style="{ top: c.at + '%' }">
            {{ p.ppe[c.key] ? '✔' : '✘' }} {{ c.label }}
          </span>
        </div>
        <div v-for="(f, i) in result.faces" :key="'f' + i" class="fbox reveal" :class="{ known: f.known }" :style="boxStyle(f.face)" />
      </template>
    </div>

    <div v-if="result && !busy" class="results">
      <div class="panel">
        <h3>{{ result.people.length }} {{ result.people.length === 1 ? 'person' : 'people' }} · {{ result.faces.length }} {{ result.faces.length === 1 ? 'face' : 'faces' }}</h3>
        <p v-if="!result.people.length" class="muted">No person found.</p>
        <div v-for="(p, i) in result.people" :key="i" class="person">
          <b>{{ p.name || 'Person ' + (i + 1) + ' (face not visible)' }}</b>
          <span class="badge" :class="p.compliant ? 'ok' : 'bad'">{{ p.compliant ? 'PPE complete' : 'PPE missing' }}</span>
          <span v-if="p.attendance" class="badge info">{{ actionText(p.attendance) }}</span>
          <div v-if="!fixing" class="ppe">
            <span v-for="c in PPE" :key="c.key" :class="optional(p, c.key) ? 'muted' : p.ppe[c.key] ? 'ok' : 'err'">{{ p.ppe[c.key] ? '✔' : '✘' }} {{ c.label }}<small v-if="optional(p, c.key)"> (optional)</small></span>
          </div>
          <div v-else class="ppe">
            <label v-for="c in PPE" :key="c.key" class="fix" :class="{ changed: fixes[i][c.key] !== p.ppe[c.key] }">
              <input v-model="fixes[i][c.key]" type="checkbox" /> {{ c.label }}</label>
          </div>
        </div>
        <p v-if="marked.length" class="ok">Attendance saved for {{ marked.length }} {{ marked.length === 1 ? 'person' : 'people' }}.</p>
        <p v-else-if="result.attendance" class="warn">Nobody recognised, so nothing was marked.</p>
        <div v-if="result.people.length" class="row fixrow">
          <button v-if="!fixing" class="ghost" @click="startFix">PPE answer wrong? Correct it</button>
          <template v-else>
            <button :disabled="!changed" @click="saveFix">Save correction ({{ changed }})</button>
            <button class="ghost" @click="fixing = false">Cancel</button>
          </template>
        </div>
        <p v-if="fixing" class="muted small">Tick what each person is really wearing. Saved photos are used only to teach the PPE checks.</p>
        <p v-if="fixMsg" class="muted small">{{ fixMsg }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Image takes the width it needs (tall photos stay narrow); results sit right beside it. */
.layout { display: flex; gap: 16px; align-items: flex-start; }
.layout > .stage { flex: 0 1 auto; }
.layout > .results { flex: 1 1 320px; min-width: 300px; max-width: 460px; }
@media (max-width: 900px) { .layout { flex-direction: column; align-items: stretch; } .layout > .stage { align-self: center; } .layout > .results { max-width: none; min-width: 0; } }
.stage { position: relative; border-radius: 10px; overflow: hidden; background: #000; }
.stage img { display: block; width: 100%; height: 100%; }
.stage.scanning img { filter: brightness(.8) saturate(1.1); }


.pbox { position: absolute; border: 2px solid; border-radius: 4px; }
.pbox.good { border-color: var(--ok); box-shadow: 0 0 14px rgba(34,197,94,.5); }
.pbox.bad { border-color: var(--bad); box-shadow: 0 0 14px rgba(239,68,68,.5); }
.fbox { position: absolute; border: 2px solid var(--warn); border-radius: 50%; }
.fbox.known { border-color: var(--acc); }
.reveal { animation: reveal .5s ease-out both; }
@keyframes reveal { from { opacity: 0; transform: scale(1.08); } to { opacity: 1; transform: scale(1); } }
.name { position: absolute; top: -22px; left: -2px; background: #020617; color: #fff; font-size: 12px; padding: 2px 8px; border-radius: 4px; white-space: nowrap; }
.name.known { background: var(--acc); color: #04121f; font-weight: 700; }
.chip { position: absolute; left: 3px; font-size: 10px; line-height: 1; padding: 2px 5px; border-radius: 3px; white-space: nowrap; color: #fff; animation: reveal .6s .3s ease-out both; }
.chip.ok { background: rgba(21,128,61,.9); } .chip.no { background: rgba(185,28,28,.9); }
.chip.opt { background: rgba(51,65,85,.85); color: #cbd5e1; }

.person { padding: 10px 0; border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; }
.ppe { width: 100%; display: grid; grid-template-columns: 1fr 1fr; font-size: 13px; }
.fix { display: flex; align-items: center; gap: 6px; padding: 2px 0; cursor: pointer; }
.fix.changed { color: var(--warn); }
.fixrow { margin-top: 10px; }
.small { font-size: 13px; }
.pickbtn { flex: 1; min-width: 200px; padding: 9px 14px; border: 1px dashed #1f5654; border-radius: 10px; cursor: pointer; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pickbtn:hover { border-color: var(--acc); color: var(--text); }
@media (max-width: 640px) {
  .controls > * { flex: 1 1 100%; }
  .chip { display: none; }
  .name { font-size: 10px; top: -18px; padding: 1px 5px; }
}
</style>


