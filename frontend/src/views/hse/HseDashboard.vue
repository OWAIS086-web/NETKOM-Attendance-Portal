<script setup>
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { api, ymd } from '../../api'
import { when } from './hse'

const day = ref(ymd(new Date()))
const d = ref(null)
const error = ref('')
async function load() {
  try { d.value = await api.get(`/api/hse/dashboard?day=${day.value}`); error.value = '' } catch (e) { error.value = e.message }
}
let timer
onMounted(() => { load(); timer = setInterval(load, 20000) })
onBeforeUnmount(() => clearInterval(timer))
const max = () => Math.max(1, ...(d.value?.week || []).map((w) => w.people))
</script>

<template>
  <div>
    <div class="row head">
      <h2>HSE AI · Safety gear</h2>
      <span class="app-grow" />
      <input v-model="day" type="date" @change="load" />
    </div>
    <p v-if="error" class="err">{{ error }}</p>
    <template v-if="d">
      <div class="tiles">
        <router-link to="/hse/present" class="panel tile link"><small class="muted">Present (recognised)</small><b>{{ d.today.present }}</b></router-link>
        <div class="panel tile"><small class="muted">Photos</small><b>{{ d.today.photos }}</b></div>
        <div class="panel tile"><small class="muted">Workers checked</small><b>{{ d.today.people }}</b></div>
        <div class="panel tile"><small class="muted">All gear on</small><b class="ok">{{ d.today.compliant }}</b></div>
        <div class="panel tile"><small class="muted">Missing something</small><b class="err">{{ d.today.not_compliant }}</b></div>
        <div class="panel tile"><small class="muted">Compliance</small><b>{{ d.today.rate == null ? '—' : d.today.rate + '%' }}</b></div>
      </div>

      <div class="grid2">
        <div class="panel">
          <h3>Missing today</h3>
          <div v-for="(n, k) in d.today.missing" :key="k" class="bar-row">
            <span>{{ k }}</span>
            <div class="bar"><i :style="{ width: (d.today.people ? (n / d.today.people) * 100 : 0) + '%' }" /></div>
            <b>{{ n }}</b>
          </div>
          <p class="muted small">Recognised from the face: {{ d.today.known }} of {{ d.today.people }} workers.</p>
        </div>
        <div class="panel">
          <h3>Last 7 days</h3>
          <div class="week">
            <div v-for="w in d.week" :key="w.day" class="wk" :title="`${w.day}: ${w.compliant}/${w.people} with all gear`">
              <div class="wk-col"><i class="all" :style="{ height: (w.people / max()) * 100 + '%' }"><i class="good" :style="{ height: (w.people ? (w.compliant / w.people) * 100 : 0) + '%' }" /></i></div>
              <small>{{ w.day.slice(5) }}</small>
            </div>
          </div>
          <p class="muted small"><span class="dot good" /> all gear on &nbsp; <span class="dot all" /> workers checked</p>
        </div>
      </div>

      <div class="panel">
        <h3>Workers missing gear on {{ d.day }}</h3>
        <div v-if="d.not_compliant.length" class="x-scroll"><table>
          <thead><tr><th>Worker</th><th>Missing</th><th>Time</th><th /></tr></thead>
          <tbody>
            <tr v-for="p in d.not_compliant" :key="p.id">
              <td>{{ p.name || 'Unknown' }} <small v-if="p.employee_id" class="muted">{{ p.employee_id }}</small></td>
              <td><span v-for="m in p.missing" :key="m" class="badge bad">{{ m }}</span></td>
              <td class="muted">{{ when(p.taken_at) }}</td>
              <td><router-link :to="`/hse/photos?photo=${p.photo_id}`">Photo</router-link></td>
            </tr>
          </tbody>
        </table></div>
        <p v-else class="muted">Nobody missing gear on this day.</p>
      </div>

      <p class="muted small">
        Queue: {{ d.queue.queued || 0 }} photos waiting · {{ d.workers }} workers with a face ·
        HSE WhatsApp: <router-link to="/hse/whatsapp">{{ d.whatsapp }}</router-link>.
        HSE AI is silent: it never writes in the group.
      </p>
    </template>
  </div>
</template>

<style scoped>
.head { margin-bottom: 8px; }
.app-grow { flex: 1; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.tile { display: flex; flex-direction: column; gap: 4px; margin: 0; }
.tile b { font-size: 28px; }
.tile.link { color: var(--text); } .tile.link:hover { border-color: #fbbf24; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; margin-top: 16px; }
.bar-row { display: grid; grid-template-columns: 120px 1fr 40px; gap: 10px; align-items: center; margin: 8px 0; }
.bar { height: 10px; background: #071a1c; border-radius: 6px; overflow: hidden; }
.bar i { display: block; height: 100%; background: linear-gradient(90deg, #f43f5e, #fb7185); }
.week { display: flex; gap: 8px; align-items: flex-end; height: 160px; }
.wk { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 4px; height: 100%; }
.wk-col { flex: 1; width: 100%; display: flex; align-items: flex-end; }
.wk-col .all { display: flex; align-items: flex-end; width: 100%; background: #1d4644; border-radius: 6px 6px 0 0; }
.wk-col .good { display: block; width: 100%; background: #22c55e; border-radius: 6px 6px 0 0; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 3px; vertical-align: middle; }
.dot.good { background: #22c55e; } .dot.all { background: #1d4644; }
.badge { margin-right: 4px; }
.small { font-size: 13px; }
th { text-align: left; color: var(--muted); font-weight: 600; padding: 6px; } td { padding: 6px; border-top: 1px solid var(--line); }
</style>
