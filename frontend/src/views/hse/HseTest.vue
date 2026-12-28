<script setup>
// Check one photo now: who is in it and which gear each worker wears. Optionally keep it (marks them present).
import { onBeforeUnmount, ref } from 'vue'
import { api } from '../../api'
import HsePhoto from './HsePhoto.vue'
import { ITEMS } from './hse'

const file = ref(null)
const preview = ref('')
const result = ref(null)
const busy = ref(false)
const error = ref('')
const save = ref(false)
const dragging = ref(false)
const sel = ref(null)
const STAGES = ['Finding workers…', 'Reading faces…', 'Checking helmets and jackets…', 'Checking shirts and shoes…']
const stage = ref(0)
let ticker

function setFile(f) {
  if (!f || !f.type.startsWith('image/')) { error.value = 'Choose a photo (JPG or PNG).'; return }
  if (preview.value) URL.revokeObjectURL(preview.value)
  file.value = f
  preview.value = URL.createObjectURL(f)
  result.value = null
  error.value = ''
  run()
}
const pick = (e) => { setFile(e.target.files[0]); e.target.value = '' }
const drop = (e) => { dragging.value = false; setFile(e.dataTransfer.files[0]) }
async function run() {
  busy.value = true
  stage.value = 0
  ticker = setInterval(() => (stage.value = Math.min(stage.value + 1, STAGES.length - 1)), 1600)
  try {
    const fd = new FormData()
    fd.append('file', file.value)
    fd.append('save', save.value ? 'true' : 'false')
    result.value = await api.form('/api/hse/test', fd)
    sel.value = null
  } catch (e) { error.value = e.message } finally { busy.value = false; clearInterval(ticker) }
}
onBeforeUnmount(() => { clearInterval(ticker); if (preview.value) URL.revokeObjectURL(preview.value) })
</script>

<template>
  <div>
    <div class="page-head">
      <div><h1>Test a photo</h1><p class="muted">Check any site photo exactly like the ones from the HSE group: every worker, their face and their gear.</p></div>
      <label class="keep"><input v-model="save" type="checkbox" /> Keep it with the site photos (marks the workers present)</label>
    </div>

    <section class="grid">
      <div class="panel stage">
        <div v-if="!preview" class="drop" :class="{ over: dragging }" @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="drop">
          <div class="pulse">🦺</div>
          <b>Drop a site photo here</b>
          <span class="muted">Workers standing, the whole body in the photo works best</span>
          <div class="row center">
            <label class="btn">Choose photo<input type="file" accept="image/*" hidden @change="pick" /></label>
            <label class="btn ghost">Take photo<input type="file" accept="image/*" capture="environment" hidden @change="pick" /></label>
          </div>
        </div>
        <template v-else>
          <div class="shot" :class="{ scanning: busy }">
            <HsePhoto v-if="result" :photo="result" :src="preview" :selected="sel" @pick="(id) => (sel = id)" />
            <img v-else :src="preview" alt="" />
            <div v-if="busy" class="beam" />
          </div>
          <div class="status">
            <template v-if="busy"><span class="spin" /> {{ STAGES[stage] }}</template>
            <template v-else-if="result">
              <b :class="result.compliant ? 'ok' : 'err'">{{ !result.people.length ? 'Nobody found in this photo' : result.compliant ? 'Everyone has all the gear' : 'Some gear is missing' }}</b>
              <span v-if="result.id" class="muted">Kept with the site photos · workers marked present</span>
            </template>
          </div>
          <div class="row center">
            <label class="btn ghost small">Another photo<input type="file" accept="image/*" hidden @change="pick" /></label>
            <button v-if="result && !busy" class="ghost small" @click="run">Check again</button>
          </div>
        </template>
        <p v-if="error" class="err">{{ error }}</p>
      </div>

      <div class="panel people">
        <h3>Workers <small v-if="result" class="muted">({{ result.people.length }})</small></h3>
        <p v-if="!result" class="muted">The result appears here: each worker with helmet, safety jacket, blue shirt and safety shoes.</p>
        <div v-for="(p, i) in result?.people || []" :key="p.id" class="worker" :class="[p.compliant ? 'good' : 'bad', { sel: sel === p.id }]" @click="sel = p.id">
          <div class="who">
            <span class="num">{{ i + 1 }}</span>
            <div><b>{{ p.name || 'Unknown worker' }}</b><small class="muted block">{{ p.employee_id || (p.face ? 'face not registered' : 'face not visible') }}<template v-if="p.name"> · match {{ Math.round(p.face_score * 100) }}%</template></small></div>
            <span class="badge" :class="p.compliant ? 'ok' : 'bad'">{{ p.compliant ? 'All gear' : 'Missing ' + p.missing.length }}</span>
          </div>
          <div class="gear">
            <span v-for="[k, label, ico] in ITEMS" :key="k" class="g" :class="p.ppe[k] ? 'yes' : 'no'">{{ ico }} {{ label }}</span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.page-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0; } .page-head p { margin: 4px 0 0; }
.keep { display: flex; gap: 8px; align-items: center; color: var(--muted); font-size: 14px; }
.grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(300px, 1fr); gap: 16px; }
@media (max-width: 960px) { .grid { grid-template-columns: 1fr; } }
.stage { display: flex; flex-direction: column; gap: 12px; min-height: 420px; justify-content: center; }
.drop { flex: 1; border: 2px dashed #6b4e16; border-radius: 16px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 28px 16px; text-align: center;
  background: radial-gradient(circle at 50% 35%, rgba(251,191,36,.08), transparent 60%); transition: all .25s; }
.drop.over { border-color: #fbbf24; transform: scale(1.01); }
.pulse { width: 88px; height: 88px; border-radius: 50%; display: grid; place-items: center; font-size: 40px; background: #2a1d05; position: relative; }
.pulse::before, .pulse::after { content: ''; position: absolute; inset: 0; border-radius: 50%; border: 2px solid #fbbf24; animation: ripple 2.4s ease-out infinite; }
.pulse::after { animation-delay: 1.2s; }
@keyframes ripple { from { transform: scale(1); opacity: .8; } to { transform: scale(1.8); opacity: 0; } }
.row.center { justify-content: center; }
.btn { display: inline-block; background: linear-gradient(180deg, #fcd34d, #f59e0b); color: #3b1d00; border-radius: 10px; padding: 9px 16px; font-weight: 600; cursor: pointer; }
.btn.ghost, button.ghost { background: transparent; color: var(--text); border: 1px solid var(--line); }
.small { padding: 6px 11px; font-size: 13px; }
.shot { position: relative; border-radius: 12px; overflow: hidden; }
.shot img { display: block; width: 100%; }
.scanning img { filter: brightness(.75) saturate(1.2); }
.beam { position: absolute; left: 0; right: 0; height: 22%; background: linear-gradient(180deg, transparent, rgba(251,191,36,.5)); border-bottom: 2px solid #fbbf24; box-shadow: 0 6px 18px #f59e0b; animation: beam 1.4s ease-in-out infinite alternate; }
@keyframes beam { from { top: -22%; } to { top: 100%; } }
.status { min-height: 40px; display: flex; flex-direction: column; align-items: center; gap: 2px; text-align: center; }
.spin { display: inline-block; width: 14px; height: 14px; border: 2px solid #fbbf24; border-right-color: transparent; border-radius: 50%; animation: spin .7s linear infinite; vertical-align: -2px; margin-right: 6px; }
@keyframes spin { to { transform: rotate(360deg); } }
.people h3 { margin-top: 0; }
.worker { border: 1px solid var(--line); border-left: 4px solid; border-radius: 12px; padding: 10px 12px; margin-bottom: 10px; cursor: pointer; animation: rise .35s ease-out both; }
.worker.good { border-left-color: #22c55e; } .worker.bad { border-left-color: #f43f5e; }
.worker.sel { box-shadow: 0 0 0 2px #fbbf24; }
@keyframes rise { from { opacity: 0; transform: translateY(8px); } }
.who { display: flex; gap: 10px; align-items: center; }
.who > div { flex: 1; min-width: 0; }
.num { width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; background: #1d4644; font-weight: 700; flex: none; }
.block { display: block; }
.gear { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.g { padding: 4px 9px; border-radius: 999px; font-size: 12px; border: 1px solid; }
.g.yes { background: #14532d; color: #bbf7d0; border-color: #22c55e; }
.g.no { background: #4c0519; color: #fecdd3; border-color: #f43f5e; }
</style>
