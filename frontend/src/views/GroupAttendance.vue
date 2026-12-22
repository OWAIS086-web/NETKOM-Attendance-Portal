<script setup>
// Attendance from photos posted in the watched WhatsApp group(s). Read-only: the bot never
// writes in the group, so this page is the only place the result is shown.
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { api, ymd, PPE_ITEMS } from '../api'
import { ask } from '../dialog'
import AuthMedia from '../components/AuthMedia.vue'

const day = ref(ymd(new Date()))
const data = ref(null)
const error = ref('')
const search = ref('')
const big = ref(null)
let timer = null

async function load() {
  error.value = ''
  try { data.value = await api.get(`/api/group/day?day=${day.value}`) } catch (e) { error.value = e.message }
}
function shift(n) {
  const d = new Date(day.value + 'T00:00:00')
  d.setDate(d.getDate() + n)
  day.value = ymd(d)
}
const isToday = computed(() => day.value === ymd(new Date()))
const hhmm = (iso) => (iso || '').slice(11, 16)
const match = (p) => p.name.toLowerCase().includes(search.value.toLowerCase())
const absent = computed(() => (data.value?.not_seen || []).filter((p) => match(p)))
const ppeMissing = (ppe) => (ppe ? PPE_ITEMS.filter((i) => i.key in ppe && !ppe[i.key]).map((i) => i.label) : [])
// "Sync today": the bot asks WhatsApp again for today's group photos (e.g. posted while it was off)
const syncing = computed(() => !!data.value?.sync?.requested_at && !data.value?.sync?.done_at)
async function syncToday() {
  error.value = ''
  try {
    await api.json('/api/bot/group-sync', {})
    day.value = ymd(new Date())
    await load()
    clearInterval(fast)
    fast = setInterval(async () => { await load(); if (!syncing.value && ++after > 8) clearInterval(fast) }, 10000)
    after = 0
  } catch (e) { error.value = e.message }
}
let fast = null
let after = 0
const ACTION = { check_in: 'checked in', already: 'already in', check_out: 'checked out' }

// Delete one photo record (its check-ins stay: delete those in Attendance records if needed)
async function removePhoto(ph) {
  if (!(await ask({ title: 'Delete this group photo?', message: `The photo from ${ph.group} at ${hhmm(ph.taken_at)} is removed.`,
    details: ['The check-ins it made stay. Delete them in Attendance records if they were wrong.'], ok: 'Delete photo', danger: true }))) return
  error.value = ''
  try {
    await api.del(`/api/group/photos/${ph.id}`)
    big.value = null
    await load()
  } catch (e) { error.value = e.message }
}
// "Remove group": stop watching it and delete its photos from this page (optionally also its check-ins)
const groupList = computed(() => {
  const known = data.value?.known_groups || []
  const extra = (data.value?.groups || []).filter((g) => !known.some((k) => k.name === g))
  return [...known, ...extra.map((g) => ({ name: g, photos: 0, watched: true }))]
})
const removed = ref('')
async function removeGroup(g) {
  const choice = await ask({ title: `Remove the group "${g.name}"?`, message: `The bot stops reading it, and its ${g.photos} photo record(s) are deleted from this page.`,
    details: g.photos > 0 ? ['Keep check-ins: attendance from its photos stays.', 'Also delete check-ins: removes the ones with no check-out yet.'] : [],
    ok: g.photos > 0 ? 'Remove, keep check-ins' : 'Remove group', alt: g.photos > 0 ? 'Remove + delete check-ins' : '', altDanger: true, danger: true })
  if (!choice) return
  const checkins = choice === 'alt'
  error.value = ''
  try {
    const r = await api.del(`/api/group?name=${encodeURIComponent(g.name)}&checkins=${checkins}`)
    removed.value = `Removed "${g.name}": ${r.photos} photo(s)` + (checkins ? `, ${r.checkins} check-in(s)` : '') + '.'
    await load()
  } catch (e) { error.value = e.message }
}

watch(day, load)
onMounted(() => { load(); timer = setInterval(() => isToday.value && load(), 30000) })
onBeforeUnmount(() => { clearInterval(timer); clearInterval(fast) })
</script>

<template>
  <div class="panel">
    <h2>WhatsApp group attendance</h2>
    <p class="muted small">
      Photos posted in <b>{{ data?.groups?.join(', ') || 'the watched group' }}</b>. Everyone recognised is marked present.
      The bot only reads the group: <b>nothing is ever sent to the group</b>, the result is shown only here.
      (Change the group on the <router-link to="/whatsapp">WhatsApp bot</router-link> page.)
    </p>
    <div class="bar">
      <button class="ghost" aria-label="Previous day" @click="shift(-1)">◀</button>
      <input type="date" v-model="day" aria-label="Day" />
      <button class="ghost" aria-label="Next day" :disabled="isToday" @click="shift(1)">▶</button>
      <button class="ghost" @click="load">Refresh</button>
      <button :disabled="syncing" @click="syncToday">{{ syncing ? 'Syncing…' : '⟳ Sync today from WhatsApp' }}</button>
      <span v-if="isToday" class="muted small">Updates every 30 seconds</span>
    </div>
    <p v-if="syncing" class="muted small">Sync asked at {{ data.sync.requested_at.slice(11, 16) }}. The bot picks it up within a minute,
      then fetches today's group photos from the bot phone. New check-ins appear here by themselves.</p>
    <p v-else-if="data?.sync?.done_at" class="muted small">Last sync {{ data.sync.done_at.replace('T', ' ').slice(0, 16) }}: {{ data.sync.note }}</p>
    <p class="muted small">Sync only reads: nothing is posted in the group. Use it if photos were posted while the bot was off or
      before the group was set up. Photos already counted are not counted twice.</p>
    <p v-if="error" class="err">{{ error }}</p>
  </div>

  <div v-if="groupList.length" class="panel">
    <h3>Groups</h3>
    <table>
      <thead><tr><th>Group</th><th>Photos</th><th>Status</th><th></th></tr></thead>
      <tbody><tr v-for="g in groupList" :key="g.name">
        <td>{{ g.name }}</td><td>{{ g.photos }}</td>
        <td><span :class="g.watched ? 'ok' : 'muted'">{{ g.watched ? 'Watched' : 'Not watched (old photos only)' }}</span></td>
        <td><button class="ghost tiny" @click="removeGroup(g)">Remove</button></td>
      </tr></tbody>
    </table>
    <p class="muted small">Remove a group you left or changed (e.g. after changing the bot's number): the bot stops reading it
      and its photos disappear from this page. You choose whether the check-ins those photos made are kept.</p>
    <span v-if="removed" class="ok">{{ removed }}</span>
  </div>

  <template v-if="data">
    <div class="stats">
      <div class="panel stat ok"><b>{{ data.present.length }}</b><span>Present (from group photos)</span></div>
      <div class="panel stat"><b>{{ data.photos.length }}</b><span>Photos posted</span></div>
      <div class="panel stat bad"><b>{{ data.not_seen.length }}</b><span>Not in any photo</span></div>
    </div>

    <div class="cols">
      <div class="panel">
        <h3>Photos</h3>
        <p v-if="!data.photos.length" class="muted">No photos posted in the group on this day.</p>
        <div v-for="ph in [...data.photos].reverse()" :key="ph.id" class="photo">
          <div class="thumb" :class="{ none: !ph.has_photo }" @click="ph.has_photo && (big = ph)">
            <AuthMedia v-if="ph.has_photo" :src="`/api/group/photos/${ph.id}`" alt="Group photo" />
            <span v-else class="muted small">photo not stored</span>
          </div>
          <div class="info">
            <span class="phead"><b>{{ hhmm(ph.taken_at) }}</b><button class="danger tiny" title="Delete this photo" @click="removePhoto(ph)">Delete</button></span>
            <span class="muted small">{{ ph.group }} · {{ ph.faces }} face{{ ph.faces === 1 ? '' : 's' }}</span>
            <ul>
              <li v-for="p in ph.people" :key="p.person_id">
                ✅ {{ p.name }} <span class="muted small">{{ ACTION[p.action] || p.action }} {{ hhmm(p.check_in) }}</span>
                <span v-if="ppeMissing(p.ppe).length" class="warn small"> · missing {{ ppeMissing(p.ppe).join(', ') }}</span>
              </li>
              <li v-if="ph.unknown" class="muted">❓ {{ ph.unknown }} face{{ ph.unknown === 1 ? '' : 's' }} not recognised</li>
              <li v-if="!ph.people.length && !ph.unknown" class="muted">No faces found</li>
            </ul>
          </div>
        </div>
      </div>

      <div>
        <div class="panel">
          <h3>Present <span class="badge ok">{{ data.present.length }}</span></h3>
          <input v-model="search" placeholder="Search name…" class="search" />
          <p v-if="!data.present.length" class="muted">Nobody yet.</p>
          <table v-else>
            <thead><tr><th>Name</th><th>First seen</th><th>Photos</th></tr></thead>
            <tbody><tr v-for="p in data.present.filter(match)" :key="p.person_id">
              <td>{{ p.name }}</td><td>{{ hhmm(p.first_seen) }}</td><td>{{ p.photos }}</td>
            </tr></tbody>
          </table>
        </div>
        <div class="panel">
          <h3>Not in any group photo <span class="badge bad">{{ absent.length }}</span></h3>
          <div class="names">
            <span v-for="p in absent" :key="p.person_id" class="chip">{{ p.name }}</span>
          </div>
          <p class="muted small">People may also have checked in another way (their own WhatsApp, the portal): see Attendance records.</p>
        </div>
      </div>
    </div>
  </template>

  <div v-if="big" class="modal" @click.self="big = null">
    <div class="panel modal-box">
      <div class="modal-head"><b>{{ big.group }} · {{ hhmm(big.taken_at) }}</b><button class="ghost tiny" @click="big = null">Close</button></div>
      <AuthMedia :src="`/api/group/photos/${big.id}`" alt="Group photo" />
    </div>
  </div>
</template>

<style scoped>
.small { font-size: 13px; }
.phead { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; }
.stat { display: flex; flex-direction: column; gap: 4px; margin-bottom: 0; }
.stat b { font-size: 28px; }
.stat span { color: var(--muted); font-size: 13px; }
.stat.ok b { color: var(--ok); }
.stat.bad b { color: var(--bad); }
.cols { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr); gap: 16px; margin-top: 16px; align-items: start; }
@media (max-width: 900px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.photo { display: grid; grid-template-columns: 180px minmax(0, 1fr); gap: 12px; padding: 10px 0; border-top: 1px solid var(--line); }
@media (max-width: 520px) { .photo { grid-template-columns: minmax(0, 1fr); } }
.thumb { height: 130px; border-radius: 10px; overflow: hidden; background: #071a1c; cursor: zoom-in; display: flex; align-items: center; justify-content: center; }
.thumb.none { cursor: default; }
.thumb :deep(img) { width: 100%; height: 130px; object-fit: cover; border-radius: 0; }
.info { display: flex; flex-direction: column; gap: 2px; }
.info ul { margin: 6px 0 0; padding-left: 0; list-style: none; display: flex; flex-direction: column; gap: 3px; font-size: 14px; }
.search { width: 100%; margin-bottom: 8px; }
.names { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 10px; }
.chip { padding: 3px 10px; border: 1px solid var(--line); border-radius: 999px; font-size: 13px; }
.warn { color: var(--warn); }
table { width: 100%; }
button.tiny { padding: 4px 10px; font-size: 12px; }
.modal { position: fixed; inset: 0; background: rgba(0,0,0,.7); display: flex; align-items: center; justify-content: center; z-index: 100; padding: 16px; }
.modal-box { max-width: min(1000px, 100%); margin: 0; }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; }
</style>
