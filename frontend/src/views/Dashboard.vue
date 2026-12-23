<script setup>
import { ref, computed, onMounted } from 'vue'
import { api, auth, sourceLabel } from '../api'

const d = ref(null)
const error = ref('')
const WEEKDAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

onMounted(async () => {
  try { d.value = await api.get('/api/dashboard') } catch (e) { error.value = e.message }
})

// Saved contacts (everyone who chatted with the bot), live from ConnectsPlus; face scans when it is unreachable
const sc = computed(() => d.value?.saved_contacts || null)
const staff = computed(() => (sc.value ? sc.value.total : d.value?.total_people || 0))
const present = computed(() => (sc.value ? sc.value.present.length : d.value?.present_today || 0))
const absent = computed(() => (sc.value ? sc.value.absent.length : d.value?.absent_today || 0))
const days = computed(() => (sc.value ? d.value.saved_last_7_days : d.value?.last_7_days || []))
const rate = computed(() => (staff.value ? Math.round((100 * present.value) / staff.value) : 0))
const ppeRate = computed(() => (d.value?.present_today ? Math.round((100 * d.value.ppe_compliant_today) / d.value.present_today) : 0))
const maxDay = computed(() => Math.max(1, ...days.value.map((x) => x.count || 0)))
const greeting = (() => { const h = new Date().getHours(); return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening' })()
const CIRC = 2 * Math.PI * 42
const ppeOk = (p) => p && Object.values(p).every(Boolean)
</script>

<template>
  <section class="hero panel">
    <div>
      <p class="muted eyebrow">{{ new Date().toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }) }}</p>
      <h1>{{ greeting }}, {{ auth.username }}</h1>
      <p class="muted">Here is today's attendance and safety overview for NETKOM.</p>
    </div>
    <div class="actions">
      <router-link to="/detect"><button>Scan &amp; mark attendance</button></router-link>
      <router-link to="/register"><button class="ghost">Register person</button></router-link>
    </div>
  </section>

  <p v-if="error" class="err">{{ error }}</p>
  <template v-if="d">
    <section class="stats">
      <div class="stat panel" style="--i: 0"><small>{{ sc ? 'Saved contacts' : 'Registered staff' }}</small><b>{{ staff }}</b>
        <span class="muted">{{ sc ? 'chatted with the bot' : 'face profiles' }}</span></div>
      <div class="stat panel" style="--i: 1"><small>Present today</small><b class="ok">{{ present }}</b>
        <span class="muted">{{ rate }}% {{ sc ? 'checked in on ConnectsPlus' : 'of staff' }}</span></div>
      <div class="stat panel" style="--i: 2"><small>Absent today</small><b class="err">{{ absent }}</b>
        <span class="muted">{{ sc ? 'not checked in on ConnectsPlus' : 'not yet scanned' }}</span></div>
      <div class="stat panel" style="--i: 3"><small>Full PPE today</small><b class="acc">{{ d.ppe_compliant_today }}</b><span class="muted">{{ ppeRate }}% of present</span></div>
    </section>

    <section class="grid2">
      <div class="panel">
        <h3>Last 7 days</h3>
        <div class="bars">
          <div v-for="(x, i) in days" :key="x.day" class="bar">
            <span class="val">{{ x.count ?? '–' }}</span>
            <i :style="{ height: ((x.count || 0) / maxDay) * 100 + '%', animationDelay: i * 70 + 'ms' }" :class="{ today: x.day === d.today }" />
            <small>{{ WEEKDAY[new Date(x.day + 'T00:00:00').getDay()] }}</small>
          </div>
        </div>
      </div>
      <div class="panel rings">
        <div class="ring">
          <svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="42" class="bg" />
            <circle cx="50" cy="50" r="42" class="fg" :style="{ strokeDasharray: CIRC, strokeDashoffset: CIRC * (1 - rate / 100) }" /></svg>
          <b>{{ rate }}%</b><small>Attendance</small>
        </div>
        <div class="ring">
          <svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="42" class="bg" />
            <circle cx="50" cy="50" r="42" class="fg alt" :style="{ strokeDasharray: CIRC, strokeDashoffset: CIRC * (1 - ppeRate / 100) }" /></svg>
          <b>{{ ppeRate }}%</b><small>PPE compliance</small>
        </div>
      </div>
    </section>

    <section v-if="sc" class="panel">
      <div class="row" style="justify-content: space-between"><h3>Saved contacts today <small class="muted">(live from ConnectsPlus)</small></h3>
        <router-link to="/missing">Missing attendance →</router-link></div>
      <div v-for="(r, i) in sc.absent" :key="'a' + r.phone" class="checkin" :style="{ animationDelay: i * 40 + 'ms' }">
        <div class="dot bad" /><div class="who"><b>{{ r.name }}</b><span class="muted">+{{ r.phone }}</span></div>
        <span class="badge bad">Not checked in</span>
      </div>
      <div v-for="r in sc.present" :key="'p' + r.phone" class="checkin">
        <div class="dot good" /><div class="who"><b>{{ r.name }}</b><span class="muted">+{{ r.phone }}</span></div>
        <span class="badge" :class="r.checked_out === false ? 'info' : 'ok'">{{ r.checked_out === false ? 'Present · not checked out' : 'Present' }}</span>
      </div>
      <p v-if="!sc.total" class="muted">No saved contacts yet. Press Sync on the Saved contacts page.</p>
    </section>

    <section class="panel">
      <div class="row" style="justify-content: space-between"><h3>Today's face check-ins <small class="muted">({{ d.checked_out_today }} checked out)</small></h3><router-link to="/attendance">View all records →</router-link></div>
      <p v-if="!d.recent.length" class="muted">No one has been marked present today yet.</p>
      <div v-for="(r, i) in d.recent" :key="r.person_id" class="checkin" :style="{ animationDelay: i * 60 + 'ms' }">
        <div class="dot" :class="!r.ppe || ppeOk(r.ppe) ? 'good' : 'bad'" />
        <div class="who"><b>{{ r.name }}</b><span class="muted">in {{ r.check_in.slice(11, 16) }}{{ r.check_out ? ' · out ' + r.check_out.slice(11, 16) : '' }} · {{ sourceLabel(r.source) }}</span></div>
        <span class="badge" :class="!r.ppe ? 'info' : ppeOk(r.ppe) ? 'ok' : 'bad'">{{ !r.ppe ? (r.source === 'manual' ? 'Manual' : 'No PPE check') : ppeOk(r.ppe) ? 'PPE complete' : 'PPE missing' }}</span>
      </div>
    </section>
  </template>
</template>

<style scoped>
.hero { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; position: relative; overflow: hidden;
  background: radial-gradient(circle at 90% -20%, rgba(45,212,191,.25), transparent 50%), linear-gradient(180deg, rgba(12,34,36,.95), rgba(8,26,28,.95)); }
.hero h1 { font-size: clamp(20px, 3vw, 28px); margin: 4px 0; }
.eyebrow { margin: 0; font-size: 13px; }
.actions { display: flex; gap: 10px; flex-wrap: wrap; }
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 16px; }
.stat { margin: 0; display: flex; flex-direction: column; gap: 4px; animation: rise .5s calc(var(--i) * 80ms) ease-out both; }
.stat small { color: var(--muted); text-transform: uppercase; font-size: 11px; letter-spacing: 1px; }
.stat b { font-size: 34px; line-height: 1.1; } .acc { color: var(--acc); }
.grid2 { display: grid; grid-template-columns: 1.6fr 1fr; gap: 16px; }
.bars { display: flex; align-items: flex-end; gap: 10px; height: 180px; padding-top: 18px; }
.bar { flex: 1; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; align-items: center; gap: 6px; position: relative; }
.bar i { width: 100%; max-width: 44px; min-height: 3px; border-radius: 8px 8px 3px 3px; background: linear-gradient(180deg, #2dd4bf, #0f766e); transform-origin: bottom; animation: grow .7s ease-out both; }
.bar i.today { background: linear-gradient(180deg, #a7f3d0, #14b8a6); box-shadow: 0 0 16px rgba(45,212,191,.5); }
.bar .val { font-size: 12px; color: var(--muted); } .bar small { color: var(--muted); font-size: 12px; }
.rings { display: flex; justify-content: space-around; align-items: center; gap: 12px; flex-wrap: wrap; }
.ring { position: relative; width: 140px; text-align: center; }
.ring svg { width: 140px; height: 140px; transform: rotate(-90deg); }
.ring circle { fill: none; stroke-width: 9; } .ring .bg { stroke: #0b2f2e; }
.ring .fg { stroke: #2dd4bf; stroke-linecap: round; transition: stroke-dashoffset 1.2s ease; filter: drop-shadow(0 0 6px rgba(45,212,191,.6)); }
.ring .fg.alt { stroke: #22c55e; }
.ring b { position: absolute; top: 48px; left: 0; right: 0; font-size: 26px; }
.ring small { display: block; color: var(--muted); margin-top: 4px; }
.checkin { display: grid; grid-template-columns: 10px minmax(0, 1fr) auto; align-items: center; gap: 12px; padding: 10px 4px; border-bottom: 1px solid var(--line); animation: rise .4s ease-out both; }
.checkin .who { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 10px; min-width: 0; }
.checkin .who b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.checkin .who .muted { font-size: 13px; }
.checkin .dot { width: 10px; height: 10px; border-radius: 50%; } .dot.good { background: var(--ok); } .dot.bad { background: var(--bad); }
.grow { flex: 1; }
@keyframes rise { from { opacity: 0; transform: translateY(12px); } }
@keyframes grow { from { transform: scaleY(0); } }
@media (max-width: 1024px) { .stats { grid-template-columns: repeat(2, 1fr); } .grid2 { grid-template-columns: 1fr; } }
@media (max-width: 640px) {
  .stat b { font-size: 26px; } .stats { gap: 10px; }
  .actions, .actions a, .actions button { width: 100%; }
  .ring, .ring svg { width: 120px; } .ring svg { height: 120px; } .ring b { top: 40px; font-size: 22px; }
}
</style>
