<script setup>
// Check one photo now. The result is revealed worker by worker: their face (and name), then each gear item,
// on the photo and in their card at the same moment, then a summary. Optionally kept (marks the workers present).
import { computed, onBeforeUnmount, ref } from 'vue'
import { api } from '../../api'
import { ITEMS, region } from './hse'

const file = ref(null)
const preview = ref('')
const result = ref(null)
const busy = ref(false)
const error = ref('')
const save = ref(false)
const dragging = ref(false)
const sel = ref(null)
const runId = ref(0)                 // restarts the animations on every new result
const STAGES = ['Acquiring targets…', 'Scanning faces…', 'Matching registered workers…', 'Checking helmets and jackets…', 'Checking shirts and shoes…']
const stage = ref(0)
let ticker

const START = 0.4                    // seconds before the first worker
const GEAR_STEP = 0.32               // between gear items of one worker
// Each worker takes FACE + 4 gear steps; with many workers it goes faster so the whole reveal stays short.
const perWorker = computed(() => Math.min(0.55 + 4 * GEAR_STEP, 7 / Math.max(1, result.value?.people.length || 1)))
const gearStep = computed(() => Math.min(GEAR_STEP, (perWorker.value - 0.2) / 4.5))
const at = (i) => START + i * perWorker.value                     // worker i's face
const gearAt = (i, j) => at(i) + 0.35 + j * gearStep.value          // worker i's gear item j
const doneAt = computed(() => at(result.value?.people.length || 0) + 0.2)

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
  result.value = null
  stage.value = 0
  ticker = setInterval(() => (stage.value = Math.min(stage.value + 1, STAGES.length - 1)), 1400)
  try {
    const fd = new FormData()
    fd.append('file', file.value)
    fd.append('save', save.value ? 'true' : 'false')
    const r = await api.form('/api/hse/test', fd)
    r.people.sort((a, b) => a.box[0] - b.box[0])        // left to right, like reading the photo
    result.value = r
    sel.value = null
    runId.value++
  } catch (e) { error.value = e.message } finally { busy.value = false; clearInterval(ticker) }
}
onBeforeUnmount(() => { clearInterval(ticker); if (preview.value) URL.revokeObjectURL(preview.value) })

const summary = computed(() => {
  const ppl = result.value?.people || []
  return {
    workers: ppl.length, ok: ppl.filter((p) => p.compliant).length, known: ppl.filter((p) => p.name).length,
    missing: ITEMS.map(([k, label, ico]) => ({ k, label, ico, n: ppl.filter((p) => !p.ppe[k]).length })).filter((m) => m.n),
  }
})
const label = (p) => p.name ? p.name.split(' ').slice(0, 2).join(' ') : 'Unknown'
const fontSize = computed(() => Math.max(12, (result.value?.width || 800) / 60))
const cx = (f) => (f[0] + f[2]) / 2
const cy = (f) => (f[1] + f[3]) / 2
const fr = (f) => Math.max(f[2] - f[0], f[3] - f[1]) * 0.85
function cross(f) {           // four crosshair ticks around the face
  const x = cx(f), y = cy(f), r = fr(f), a = r * 0.55, b = r * 1.35
  return `M${x} ${y - b}V${y - a}M${x} ${y + a}V${y + b}M${x - b} ${y}H${x - a}M${x + a} ${y}H${x + b}`
}
function brackets(f) {        // target-lock corners on the face
  const [x1, y1, x2, y2] = f, k = (x2 - x1) * 0.28
  return `M${x1} ${y1 + k}V${y1}H${x1 + k}M${x2 - k} ${y1}H${x2}V${y1 + k}M${x2} ${y2 - k}V${y2}H${x2 - k}M${x1 + k} ${y2}H${x1}V${y2 - k}`
}
const tagText = (p, i) => `${String(i + 1).padStart(2, '0')} ${p.name ? 'MATCH · ' + label(p).toUpperCase() : p.face ? 'UNKNOWN SUBJECT' : 'NO FACE'}`
const headline = computed(() => {
  const r = result.value
  if (!r || !r.people.length) return 'NO SUBJECTS FOUND'
  return r.compliant ? `ALL CLEAR · ${summary.value.workers} WORKERS FULLY EQUIPPED` : `ALERT · ${summary.value.workers - summary.value.ok} OF ${summary.value.workers} MISSING GEAR`
})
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
            <img :src="preview" alt="" />
            <div class="scanlines" />
            <template v-if="busy">
              <div class="grid-fx" />
              <div class="iris">
                <div class="sweep" />
                <svg viewBox="0 0 200 200">
                  <circle cx="100" cy="100" r="96" class="r1" /><circle cx="100" cy="100" r="82" class="r2" />
                  <circle cx="100" cy="100" r="66" class="r3" /><circle cx="100" cy="100" r="48" class="r4" />
                  <path d="M100 0v22M100 178v22M0 100h22M178 100h22" class="ticks" />
                  <circle cx="100" cy="100" r="3" class="dot" />
                </svg>
              </div>
              <div class="hud-text"><span :key="stage" class="type">{{ STAGES[stage].toUpperCase() }}</span></div>
              <i class="corner tl" /><i class="corner tr" /><i class="corner bl" /><i class="corner br" />
            </template>
            <svg v-if="result" :key="runId" class="reveal" :viewBox="`0 0 ${result.width} ${result.height}`" preserveAspectRatio="xMidYMid meet">
              <g v-for="(p, i) in result.people" :key="p.id" class="worker" :class="{ sel: sel === p.id, dim: sel !== null && sel !== p.id }" @click="sel = sel === p.id ? null : p.id">
                <rect class="body" :class="p.compliant ? 'yes' : 'no'" pathLength="100" :x="p.box[0]" :y="p.box[1]" :width="p.box[2] - p.box[0]" :height="p.box[3] - p.box[1]"
                      rx="10" :style="{ animationDelay: at(i) + 's' }" />
                <g v-if="p.face" class="lock" :class="p.name ? 'known' : 'unknown'" :style="{ animationDelay: at(i) + 's' }">
                  <circle :cx="cx(p.face)" :cy="cy(p.face)" :r="fr(p.face)" class="ring" />
                  <path :d="cross(p.face)" class="cross" />
                  <path :d="brackets(p.face)" class="brk" />
                </g>
                <rect v-for="([k], j) in ITEMS" :key="k" class="gear" :class="p.ppe[k] ? 'yes' : 'no'" pathLength="100" v-bind="region(p.box, k)" rx="8"
                      :style="{ animationDelay: gearAt(i, j) + 's' }" />
                <g class="tag" :style="{ animationDelay: at(i) + 0.3 + 's' }">
                  <rect :x="p.box[0]" :y="Math.max(0, p.box[1] - fontSize * 1.8)" :width="tagText(p, i).length * fontSize * 0.66 + fontSize" :height="fontSize * 1.55"
                        :class="p.name ? 'known' : 'unknown'" />
                  <text :x="p.box[0] + fontSize * 0.5" :y="Math.max(0, p.box[1] - fontSize * 1.8) + fontSize * 1.1" :font-size="fontSize">{{ tagText(p, i) }}</text>
                </g>
              </g>
            </svg>
            <template v-if="result">
              <div :key="'lb' + runId" class="bar top" :style="{ animationDelay: doneAt + 's' }" />
              <div :key="'lb2' + runId" class="bar bottom" :class="!result.people.length ? 'none' : result.compliant ? 'good' : 'bad'" :style="{ animationDelay: doneAt + 's' }">
                <span class="bar-text" :style="{ animationDelay: doneAt + 0.45 + 's' }">{{ headline }}</span>
              </div>
            </template>
          </div>

          <div class="status">
            <template v-if="busy"><span class="spin" /> {{ STAGES[stage] }}</template>
            <div v-else-if="result" :key="'v' + runId" class="verdict" :class="!result.people.length ? 'none' : result.compliant ? 'good' : 'bad'" :style="{ animationDelay: doneAt + 's' }">
              <span class="v-ico">{{ !result.people.length ? '🔍' : result.compliant ? '✅' : '⚠️' }}</span>
              <div>
                <b>{{ !result.people.length ? 'Nobody found in this photo' : result.compliant ? 'Everyone has all the gear' : `${summary.workers - summary.ok} of ${summary.workers} workers are missing gear` }}</b>
                <small v-if="result.id" class="muted block">Kept with the site photos · workers marked present</small>
              </div>
            </div>
          </div>
          <div class="row center">
            <label class="btn ghost small">Another photo<input type="file" accept="image/*" hidden @change="pick" /></label>
            <button v-if="result && !busy" class="ghost small" @click="runId++">Replay</button>
            <button v-if="result && !busy" class="ghost small" @click="run">Check again</button>
          </div>
        </template>
        <p v-if="error" class="err">{{ error }}</p>
      </div>

      <div class="panel people">
        <template v-if="result">
          <div :key="'s' + runId" class="stats">
            <div class="stat" :style="{ animationDelay: '0.1s' }"><b>{{ summary.workers }}</b><span>Workers</span></div>
            <div class="stat good" :style="{ animationDelay: doneAt + 's' }"><b>{{ summary.ok }}</b><span>All gear</span></div>
            <div class="stat bad" :style="{ animationDelay: doneAt + 0.1 + 's' }"><b>{{ summary.workers - summary.ok }}</b><span>Missing</span></div>
            <div class="stat" :style="{ animationDelay: doneAt + 0.2 + 's' }"><b>{{ summary.known }}</b><span>Recognised</span></div>
          </div>
          <div v-if="summary.missing.length" :key="'m' + runId" class="missing" :style="{ animationDelay: doneAt + 0.3 + 's' }">
            <span v-for="m in summary.missing" :key="m.k" class="miss">{{ m.ico }} {{ m.n }} without {{ m.label.toLowerCase() }}</span>
          </div>
        </template>
        <h3>Workers</h3>
        <p v-if="!result && !busy" class="muted">The result appears here, worker by worker: face, helmet, safety jacket, blue shirt and safety shoes.</p>
        <div v-if="busy" class="skeleton"><i /><i /><i /></div>
        <div v-for="(p, i) in result?.people || []" :key="runId + '-' + p.id" class="card" :class="[p.compliant ? 'good' : 'bad', { sel: sel === p.id }]"
             :style="{ animationDelay: at(i) + 's' }" @click="sel = sel === p.id ? null : p.id">
          <div class="who">
            <span class="num">{{ i + 1 }}</span>
            <div><b>{{ p.name || 'Unknown worker' }}</b>
              <small class="muted block">{{ p.employee_id || (p.face ? 'face not registered' : 'face not visible') }}<template v-if="p.name"> · match {{ Math.round(p.face_score * 100) }}%</template></small></div>
            <span class="badge" :class="p.compliant ? 'ok' : 'bad'" :style="{ animationDelay: gearAt(i, 3) + 0.25 + 's' }">{{ p.compliant ? 'All gear' : 'Missing ' + p.missing.length }}</span>
          </div>
          <div class="gear">
            <span v-for="([k, lbl, ico], j) in ITEMS" :key="k" class="g" :class="p.ppe[k] ? 'yes' : 'no'" :style="{ animationDelay: gearAt(i, j) + 's' }">{{ ico }} {{ lbl }} {{ p.ppe[k] ? '✓' : '✗' }}</span>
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
.grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(300px, 1fr); gap: 16px; align-items: start; }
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
.block { display: block; }

/* photo + scanning effect: spy HUD in black, gold and red */
.shot { position: relative; border-radius: 12px; overflow: hidden; background: #000; border: 1px solid #3a2f0b; box-shadow: 0 0 0 1px #000, 0 18px 40px rgba(0,0,0,.5); }
.shot img { display: block; width: 100%; transition: filter .5s; }
.scanning img { filter: brightness(.45) contrast(1.15) sepia(.5) saturate(1.4) hue-rotate(-12deg); }
.scanlines { position: absolute; inset: 0; pointer-events: none; background: repeating-linear-gradient(0deg, rgba(0,0,0,.22) 0 1px, transparent 1px 3px); mix-blend-mode: multiply; }
.grid-fx { position: absolute; inset: 0; background-image: linear-gradient(rgba(212,175,55,.10) 1px, transparent 1px), linear-gradient(90deg, rgba(212,175,55,.10) 1px, transparent 1px);
  background-size: 36px 36px; animation: gridmove 3s linear infinite; mask-image: radial-gradient(circle at 50% 50%, #000 35%, transparent 80%); }
@keyframes gridmove { to { background-position: 0 36px; } }
.iris { position: absolute; left: 50%; top: 50%; width: min(62%, 420px); aspect-ratio: 1; transform: translate(-50%, -50%); animation: irisin .6s cubic-bezier(.2, .9, .3, 1.2) both; }
@keyframes irisin { from { transform: translate(-50%, -50%) scale(2.4) rotate(-60deg); opacity: 0; } }
.iris svg { position: absolute; inset: 0; width: 100%; height: 100%; }
.iris circle { fill: none; transform-origin: 100px 100px; }
.r1 { stroke: #d4af37; stroke-width: 1.5; stroke-dasharray: 2 6; animation: spin 18s linear infinite; }
.r2 { stroke: #d4af37; stroke-width: 3; stroke-dasharray: 60 20 8 20; animation: spin 5s linear infinite reverse; filter: drop-shadow(0 0 4px #d4af37); }
.r3 { stroke: #e11d48; stroke-width: 1.5; stroke-dasharray: 120 40; animation: spin 2.6s linear infinite; }
.r4 { stroke: #f5d76e; stroke-width: 1; stroke-dasharray: 4 4; animation: spin 9s linear infinite reverse; }
.ticks { stroke: #d4af37; stroke-width: 2; }
.dot { fill: #e11d48; animation: blink .6s ease-in-out infinite alternate; }
.sweep { position: absolute; inset: 4%; border-radius: 50%; background: conic-gradient(from 0deg, rgba(212,175,55,.45), rgba(212,175,55,0) 22%, transparent 100%); animation: spin 1.8s linear infinite; }
.hud-text { position: absolute; left: 0; right: 0; bottom: 9%; text-align: center; }
.type { display: inline-block; overflow: hidden; white-space: nowrap; border-right: 2px solid #d4af37; color: #f5d76e; letter-spacing: .25em;
  font: 600 13px/1.6 Consolas, "Courier New", monospace; background: rgba(0,0,0,.55); padding: 2px 8px; animation: typing 1s steps(34) both, caret .5s step-end infinite; }
@keyframes typing { from { max-width: 0; } to { max-width: 100%; } }
@keyframes caret { 50% { border-color: transparent; } }
.corner { position: absolute; width: 30px; height: 30px; border: 3px solid #d4af37; animation: blink 1s ease-in-out infinite alternate; }
.corner.tl { left: 12px; top: 12px; border-right: 0; border-bottom: 0; } .corner.tr { right: 12px; top: 12px; border-left: 0; border-bottom: 0; }
.corner.bl { left: 12px; bottom: 12px; border-right: 0; border-top: 0; } .corner.br { right: 12px; bottom: 12px; border-left: 0; border-top: 0; }
@keyframes blink { from { opacity: .35; } to { opacity: 1; } }

/* the reveal on the photo */
.reveal { position: absolute; inset: 0; width: 100%; height: 100%; }
.worker { cursor: pointer; transition: opacity .25s; }
.worker.dim { opacity: .2; }
.reveal rect, .reveal circle, .reveal path { fill: transparent; vector-effect: non-scaling-stroke; }
.reveal .body, .reveal .gear { stroke-dasharray: 100; stroke-dashoffset: 100; opacity: 0; animation: outline .5s ease-out forwards; }
.reveal .body { stroke-width: 1.5; stroke-opacity: .6; stroke-dasharray: 100; }
.reveal .body.yes { stroke: #d4af37; } .reveal .body.no { stroke: #e11d48; }
.reveal .gear { stroke-width: 2.5; }
.reveal .gear.yes { stroke: #f5d76e; filter: drop-shadow(0 0 3px #d4af37); } .reveal .gear.no { stroke: #ff3b5c; filter: drop-shadow(0 0 3px #e11d48); }
.worker.sel .body { stroke-width: 4; stroke-opacity: 1; }
@keyframes outline { 0% { opacity: 1; stroke-dashoffset: 100; } 75% { stroke-dashoffset: 0; } 100% { opacity: 1; stroke-dashoffset: 0; fill: rgba(212,175,55,.05); } }
/* target lock: the reticle zooms in spinning and snaps onto the face */
.lock { transform-box: fill-box; transform-origin: center; opacity: 0; animation: lockon .55s cubic-bezier(.2, .9, .3, 1.15) forwards; }
@keyframes lockon { 0% { opacity: 0; transform: scale(3.2) rotate(120deg); } 60% { opacity: 1; } 80% { transform: scale(.92) rotate(-4deg); } 100% { opacity: 1; transform: scale(1) rotate(0); } }
.lock .ring { stroke-width: 1.5; stroke-dasharray: 6 4; }
.lock .cross { stroke-width: 2; }
.lock .brk { stroke-width: 3; }
.lock.known .ring, .lock.known .cross, .lock.known .brk { stroke: #f5d76e; filter: drop-shadow(0 0 4px #d4af37); }
.lock.unknown .ring, .lock.unknown .cross, .lock.unknown .brk { stroke: #ff3b5c; filter: drop-shadow(0 0 4px #e11d48); }
.tag { clip-path: inset(0 100% 0 0); animation: wipe .7s steps(18) forwards; }
@keyframes wipe { to { clip-path: inset(0 0 0 0); } }
.tag rect { fill: rgba(0,0,0,.82); stroke-width: 1.5; }
.tag rect.known { stroke: #d4af37; } .tag rect.unknown { stroke: #e11d48; }
.tag text { fill: #f5d76e; font-weight: 700; letter-spacing: .08em; font-family: Consolas, "Courier New", monospace; }
@keyframes fadein { to { opacity: 1; } }
/* cinematic verdict: letterbox bars close in, the line is typed */
.bar { position: absolute; left: 0; right: 0; height: 13%; background: #000; transform: scaleY(0); animation: bar .5s cubic-bezier(.7, 0, .2, 1) forwards; }
.bar.top { top: 0; transform-origin: top; } .bar.bottom { bottom: 0; transform-origin: bottom; display: grid; place-items: center; border-top: 1px solid #3a2f0b; }
.bar.bottom.bad { border-top-color: #e11d48; } .bar.bottom.good { border-top-color: #d4af37; }
@keyframes bar { to { transform: scaleY(1); } }
.bar-text { font: 700 clamp(11px, 1.6vw, 17px)/1 Consolas, "Courier New", monospace; letter-spacing: .28em; white-space: nowrap; overflow: hidden; max-width: 0;
  animation: typing 1.1s steps(40) forwards; }
.good .bar-text { color: #f5d76e; text-shadow: 0 0 10px #d4af37; } .bad .bar-text { color: #ff3b5c; text-shadow: 0 0 10px #e11d48; } .none .bar-text { color: #aaa; }

.status { min-height: 48px; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
.spin { display: inline-block; width: 14px; height: 14px; border: 2px solid #d4af37; border-right-color: transparent; border-radius: 50%; animation: spin .7s linear infinite; vertical-align: -2px; margin-right: 6px; }
@keyframes spin { to { transform: rotate(360deg); } }
.verdict { display: flex; gap: 12px; align-items: center; padding: 10px 16px; border-radius: 14px; border: 1px solid; text-align: left; opacity: 0; animation: pop .45s cubic-bezier(.3, 1.6, .5, 1) forwards; }
.verdict.good { border-color: #d4af37; background: rgba(212,175,55,.08); } .verdict.bad { border-color: #e11d48; background: rgba(225,29,72,.1); }
.verdict.none { border-color: var(--line); }
.v-ico { font-size: 26px; }
@keyframes pop { from { opacity: 0; transform: scale(.6); } to { opacity: 1; transform: scale(1); } }

/* right side */
.people h3 { margin: 14px 0 10px; font: 700 13px Consolas, monospace; letter-spacing: .3em; color: #d4af37; text-transform: uppercase; }
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.stat { display: flex; flex-direction: column; align-items: center; padding: 10px 4px; border-radius: 6px; border: 1px solid #3a2f0b; background: #050505; opacity: 0; animation: pop .4s cubic-bezier(.3, 1.6, .5, 1) forwards; }
.stat b { font: 700 24px Consolas, monospace; color: #f5d76e; } .stat span { font-size: 11px; color: var(--muted); letter-spacing: .12em; text-transform: uppercase; }
.stat.good b { color: #f5d76e; text-shadow: 0 0 8px #d4af37; } .stat.bad b { color: #ff3b5c; text-shadow: 0 0 8px #e11d48; }
.missing { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; opacity: 0; animation: fadein .4s forwards; }
.miss { padding: 4px 10px; border-radius: 4px; font: 600 12px Consolas, monospace; background: #2a0610; color: #ff8fa3; border: 1px solid #e11d48; }
.skeleton i { display: block; height: 76px; border-radius: 12px; margin-bottom: 10px; background: linear-gradient(90deg, #0c2224 25%, #143436 50%, #0c2224 75%); background-size: 200% 100%; animation: shimmer 1.2s linear infinite; }
@keyframes shimmer { to { background-position: -200% 0; } }
.card { border: 1px solid #2c2510; background: linear-gradient(90deg, rgba(212,175,55,.05), transparent 60%); border-left: 4px solid; border-radius: 12px; padding: 10px 12px; margin-bottom: 10px; cursor: pointer; opacity: 0; animation: rise .4s ease-out forwards; transition: box-shadow .2s; }
.card.good { border-left-color: #d4af37; } .card.bad { border-left-color: #e11d48; }
.card.sel { box-shadow: 0 0 0 2px #fbbf24; }
@keyframes rise { from { opacity: 0; transform: translateX(14px); } to { opacity: 1; transform: none; } }
.who { display: flex; gap: 10px; align-items: center; }
.who > div { flex: 1; min-width: 0; }
.who .badge { opacity: 0; animation: pop .35s forwards; }
.num { width: 30px; height: 26px; border-radius: 4px; display: grid; place-items: center; background: #000; color: #f5d76e; border: 1px solid #d4af37; font: 700 12px Consolas, monospace; flex: none; }
.gear { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.g { padding: 4px 9px; border-radius: 999px; font-size: 12px; border: 1px solid; opacity: 0; animation: pop .3s cubic-bezier(.3, 1.6, .5, 1) forwards; }
.g.yes { background: #1c1606; color: #f5d76e; border-color: #d4af37; }
.g.no { background: #2a0610; color: #ff8fa3; border-color: #e11d48; }
</style>
