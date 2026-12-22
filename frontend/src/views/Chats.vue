<script setup>
// Every message in the bot's private WhatsApp chats, both ways, shown like WhatsApp: what people sent (left)
// and what Rehnuma, the bot, answered or sent first (right), with the real photos and videos.
// Nothing can be sent from here; HR can delete a whole chat (the portal's copy only).
import { ref, computed, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { api } from '../api'
import { ask } from '../dialog'
import Avatar from '../components/Avatar.vue'
import ChatMedia from '../components/ChatMedia.vue'

const chats = ref([])
const current = ref(null)          // phone
const messages = ref([])
const search = ref('')
const error = ref('')
const box = ref(null)
const big = ref('')                // photo shown full screen
const newBelow = ref(false)
let timer = null

const KIND = { photo: '📷 Photo', video: '🎥 Video', location: '📍 Location', image: '📷 Photo' }
const who = (c) => c.name || '+' + c.phone
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  const digits = q.replace(/\D/g, '')
  return chats.value.filter((c) => !q || who(c).toLowerCase().includes(q) || (digits && c.phone.includes(digits)))
})
const active = computed(() => chats.value.find((c) => c.phone === current.value))

function listTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  const now = new Date()
  if (d.toDateString() === now.toDateString()) return iso.slice(11, 16)
  const y = new Date(now); y.setDate(now.getDate() - 1)
  if (d.toDateString() === y.toDateString()) return 'Yesterday'
  return d.toLocaleDateString(undefined, { day: '2-digit', month: '2-digit', year: '2-digit' })
}
function dayLabel(iso) {
  const t = listTime(iso)
  return t.includes(':') ? 'Today' : t === 'Yesterday' ? t : new Date(iso).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
}
const newDay = (i) => i === 0 || messages.value[i - 1].at.slice(0, 10) !== messages.value[i].at.slice(0, 10)
const first = (i) => i === 0 || newDay(i) || messages.value[i - 1].direction !== messages.value[i].direction
const preview = (m) => plain(m.text) || KIND[m.kind] || ''
// WhatsApp formatting: *bold*, _italic_, ~strike~, ```mono``` (text is escaped first, so no HTML gets in)
function fmt(text) {
  const esc = (text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
  const edge = '(^|[\\s([{"\'.,!?:;])'
  return esc
    .replace(/```([\s\S]+?)```/g, '<code>$1</code>')
    .replace(new RegExp(edge + '\\*(\\S(?:[^*\\n]*\\S)?)\\*(?=$|[\\s)\\]}.,!?:;])', 'g'), '$1<b>$2</b>')
    .replace(new RegExp(edge + '_(\\S(?:[^_\\n]*\\S)?)_(?=$|[\\s)\\]}.,!?:;])', 'g'), '$1<i>$2</i>')
    .replace(new RegExp(edge + '~(\\S(?:[^~\\n]*\\S)?)~(?=$|[\\s)\\]}.,!?:;])', 'g'), '$1<s>$2</s>')
}
const plain = (text) => (text || '').replace(/[*_~`]/g, '')
const mapUrl = (t) => `https://www.google.com/maps?q=${encodeURIComponent(t)}`

async function loadChats() {
  try { chats.value = await api.get('/api/chats'); error.value = '' } catch (e) { error.value = e.message }
}
function atEnd() {
  const el = box.value
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
async function toEnd() {
  await nextTick()
  if (box.value) box.value.scrollTop = box.value.scrollHeight
  newBelow.value = false
}
async function loadMessages(scroll = false) {
  if (!current.value) return
  const phone = current.value
  const end = atEnd()
  const before = messages.value.length
  let rows
  try { rows = await api.get(`/api/chats/${phone}`) } catch (e) { error.value = e.message; return }
  if (phone !== current.value) return
  messages.value = rows
  if (scroll || end) await toEnd()
  else if (rows.length > before) newBelow.value = true
}
const deleting = ref(false)
async function deleteChat() {
  const c = active.value
  if (!c || !(await ask({ title: `Delete chat with ${who(c)}?`, message: `All ${c.count} messages and their photos and videos are removed from the portal.`,
    details: ["The chat on the bot's phone is not touched.", 'New messages from this number appear here again.'], ok: 'Delete chat', danger: true }))) return
  deleting.value = true
  try {
    await api.del(`/api/chats/${c.phone}`)
    chats.value = chats.value.filter((x) => x.phone !== c.phone)
    current.value = null
    error.value = ''
  } catch (e) { error.value = e.message } finally { deleting.value = false }
}
function onScroll() { if (atEnd()) newBelow.value = false }
watch(current, () => { messages.value = []; loadMessages(true) })

onMounted(async () => {
  await loadChats()
  if (!current.value && chats.value.length && window.innerWidth > 800) current.value = chats.value[0].phone
  timer = setInterval(() => { loadChats(); loadMessages() }, 5000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <p v-if="error" class="err">{{ error }}</p>
  <div class="wa" :class="{ reading: current }">
    <!-- chat list -->
    <aside class="side">
      <header class="bar">
        <img src="/rehnuma.jpg" alt="Rehnuma" class="me" />
        <div class="grow"><b>Chats</b><small>Rehnuma · WhatsApp bot</small></div>
      </header>
      <div class="find"><span>🔍</span><input v-model="search" placeholder="Search name or number" /></div>
      <div class="rows">
        <p v-if="!chats.length" class="none">No messages yet. They appear here as soon as someone writes to the bot.</p>
        <button v-for="c in filtered" :key="c.phone" class="row" :class="{ on: c.phone === current }" @click="current = c.phone">
          <Avatar :id="c.person_id" :name="c.name || '#'" :has-photo="c.has_photo" :size="49" />
          <span class="mid">
            <span class="line"><b class="one">{{ who(c) }}</b><small :class="{ fresh: listTime(c.last.at).includes(':') }">{{ listTime(c.last.at) }}</small></span>
            <span class="line">
              <span class="one sub"><span v-if="c.last.direction === 'out'" class="tick">✓✓</span> {{ preview(c.last) }}</span>
              <span class="count">{{ c.count }}</span>
            </span>
          </span>
        </button>
      </div>
    </aside>

    <!-- conversation -->
    <section class="main">
      <template v-if="active">
        <header class="bar">
          <button class="back" aria-label="Back" @click="current = null">←</button>
          <Avatar :id="active.person_id" :name="active.name || '#'" :has-photo="active.has_photo" :size="42" />
          <div class="grow">
            <b>{{ who(active) }}</b>
            <small>+{{ active.phone }}<template v-if="!active.name"> · not on the employee list</template></small>
          </div>
          <span class="botchip"><img src="/rehnuma.jpg" alt="" />Rehnuma</span>
          <button class="del" :disabled="deleting" title="Delete chat" aria-label="Delete chat" @click="deleteChat">
            <svg viewBox="0 0 24 24"><path d="M9 3h6l1 1h4v2H4V4h4l1-1Zm-3 5h12l-1 13H7L6 8Zm4 2v9h1.5v-9H10Zm3.5 0v9H15v-9h-1.5Z" /></svg>
          </button>
        </header>

        <div ref="box" class="msgs" @scroll="onScroll">
          <div class="note">🔒 Messages between {{ who(active) }} and Rehnuma, the attendance bot. Nothing is sent from this page.</div>
          <template v-for="(m, i) in messages" :key="m.id">
            <div v-if="newDay(i)" class="day"><span>{{ dayLabel(m.at) }}</span></div>
            <div class="msg" :class="[m.direction, { first: first(i) }]">
              <div class="bubble" :class="{ pic: m.media }">
                <ChatMedia v-if="m.media" :src="`/api/chats/media/${m.id}`" @open="big = $event" />
                <div v-else-if="m.kind === 'photo' || m.kind === 'video' || m.kind === 'image'" class="nomedia">{{ KIND[m.kind] }}</div>
                <a v-if="m.kind === 'location'" :href="mapUrl(m.text)" target="_blank" rel="noopener" class="loc">
                  <span class="pin">📍</span><span><b>Location</b><br /><small>{{ m.text }} · open map</small></span>
                </a>
                <span v-else-if="m.text" class="txt" v-html="fmt(m.text)" />
                <span class="meta">{{ m.at.slice(11, 16) }}<span v-if="m.direction === 'out'" class="tick">✓✓</span></span>
              </div>
            </div>
          </template>
        </div>
        <button v-if="newBelow" class="down" @click="toEnd">↓ New messages</button>

        <footer class="foot">
          <span>🔒 Only Rehnuma replies in these chats. You can read them here; nothing is sent from this page.</span>
        </footer>
      </template>
      <div v-else class="welcome">
        <img src="/rehnuma.jpg" alt="Rehnuma" />
        <h3>Rehnuma chats</h3>
        <p>Choose a chat to see every message: what employees sent, with their photos and videos, and what the bot replied.</p>
      </div>
    </section>
  </div>

  <div v-if="big" class="lightbox" @click="big = ''"><img :src="big" alt="" /></div>
</template>

<style scoped>
.wa {
  --wa-bg: #0b141a; --wa-side: #111b21; --wa-bar: #202c33; --wa-in: #202c33; --wa-out: #005c4b;
  --wa-text: #e9edef; --wa-sub: #8696a0; --wa-line: #222d34; --wa-green: #00a884; --wa-tick: #53bdeb;
  display: grid; grid-template-columns: minmax(280px, 30%) 1fr; height: calc(100vh - 120px); min-height: 480px;
  border-radius: 14px; overflow: hidden; border: 1px solid var(--wa-line); color: var(--wa-text); background: var(--wa-side);
  font-family: 'Segoe UI', Helvetica, Arial, sans-serif;
}
.bar { display: flex; align-items: center; gap: 12px; height: 60px; padding: 0 16px; background: var(--wa-bar); flex: none; }
.bar .grow { flex: 1; min-width: 0; display: flex; flex-direction: column; line-height: 1.25; }
.bar small { color: var(--wa-sub); font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.me { width: 40px; height: 40px; border-radius: 50%; background: #fff; object-fit: cover; }

/* list */
.side { display: flex; flex-direction: column; border-right: 1px solid var(--wa-line); min-height: 0; }
.find { display: flex; align-items: center; gap: 10px; margin: 8px 12px; padding: 0 14px; height: 36px; border-radius: 8px; background: var(--wa-bar); color: var(--wa-sub); }
.find input { flex: 1; background: none; border: 0; outline: 0; color: var(--wa-text); padding: 0; height: 100%; box-shadow: none; }
.rows { flex: 1; overflow-y: auto; }
.none { color: var(--wa-sub); padding: 24px; text-align: center; font-size: 14px; }
.row { display: flex; align-items: center; gap: 13px; width: 100%; padding: 0 0 0 13px; background: none; border: 0; color: inherit; text-align: left; cursor: pointer; border-radius: 0; }
.row:hover { background: #202c33; }
.row.on { background: #2a3942; }
.mid { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; padding: 13px 15px 13px 0; border-bottom: 1px solid var(--wa-line); }
.line { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.line b { font-weight: 500; font-size: 16px; }
.line small { color: var(--wa-sub); font-size: 12px; flex: none; }
.line small.fresh { color: var(--wa-green); }
.one { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sub { color: var(--wa-sub); font-size: 14px; }
.count { flex: none; min-width: 20px; height: 20px; padding: 0 6px; border-radius: 10px; background: var(--wa-green); color: #111b21; font-size: 12px; font-weight: 600; display: grid; place-items: center; }

/* conversation */
.main { position: relative; display: flex; flex-direction: column; min-height: 0; background: var(--wa-bg); }
.back { display: none; background: none; border: 0; color: var(--wa-text); font-size: 22px; padding: 0 4px; }
.botchip { display: flex; align-items: center; gap: 8px; padding: 4px 12px 4px 4px; border-radius: 20px; background: rgba(255,255,255,.06); font-size: 13px; color: var(--wa-sub); }
.del { flex: none; display: grid; place-items: center; width: 38px; height: 38px; padding: 0; border: 0; border-radius: 50%; background: none; color: var(--wa-sub); cursor: pointer; }
.del svg { width: 21px; height: 21px; fill: currentColor; }
.del:hover { background: rgba(241,92,109,.15); color: #f15c6d; }
.botchip img { width: 26px; height: 26px; border-radius: 50%; background: #fff; }
.msgs {
  flex: 1; overflow-y: auto; padding: 12px 7%; display: flex; flex-direction: column;
  background-color: var(--wa-bg);
  background-image: radial-gradient(rgba(255,255,255,.035) 1.2px, transparent 1.3px), radial-gradient(rgba(255,255,255,.025) 1px, transparent 1.1px);
  background-size: 26px 26px, 13px 13px; background-position: 0 0, 6px 9px;
}
.note { align-self: center; max-width: 520px; margin: 8px 0 12px; padding: 6px 12px; border-radius: 8px; background: #182229; color: #ffd279; font-size: 12.5px; text-align: center; }
.day { align-self: center; margin: 10px 0 8px; position: sticky; top: 6px; z-index: 1; }
.day span { display: inline-block; padding: 5px 12px; border-radius: 8px; background: #182229; color: var(--wa-sub); font-size: 12.5px; box-shadow: 0 1px .5px rgba(11,20,26,.13); }
.msg { display: flex; margin-top: 2px; }
.msg.first { margin-top: 10px; }
.msg.out { justify-content: flex-end; }
.bubble { position: relative; max-width: min(65%, 520px); padding: 6px 7px 8px 9px; border-radius: 8px; font-size: 14.2px; line-height: 19px; box-shadow: 0 1px .5px rgba(11,20,26,.13); }
.in .bubble { background: var(--wa-in); }
.out .bubble { background: var(--wa-out); }
.msg.first.in .bubble { border-top-left-radius: 0; }
.msg.first.out .bubble { border-top-right-radius: 0; }
.msg.first.in .bubble::before, .msg.first.out .bubble::before { content: ''; position: absolute; top: 0; width: 8px; height: 13px; }
.msg.first.in .bubble::before { left: -8px; background: var(--wa-in); clip-path: polygon(0 0, 100% 0, 100% 100%); }
.msg.first.out .bubble::before { right: -8px; background: var(--wa-out); clip-path: polygon(0 0, 100% 0, 0 100%); }
.bubble.pic { padding: 3px 3px 6px; width: 330px; }
.bubble.pic .txt { display: block; padding: 6px 6px 0; }
.txt { white-space: pre-wrap; word-break: break-word; }
.txt :deep(code) { font-family: Consolas, monospace; font-size: 13px; }
.meta { float: right; margin: 6px 0 -5px 12px; font-size: 11px; color: rgba(233,237,239,.6); white-space: nowrap; position: relative; top: 3px; }
.bubble.pic .meta { margin-right: 4px; }
.tick { color: var(--wa-tick); margin-left: 3px; letter-spacing: -3px; padding-right: 3px; }
.sub .tick { margin: 0 2px 0 0; }
.nomedia { padding: 6px 4px; color: var(--wa-sub); }
.loc { display: flex; align-items: center; gap: 10px; padding: 6px 4px; color: var(--wa-text); text-decoration: none; }
.loc .pin { font-size: 28px; }
.loc small { color: var(--wa-tick); }
.down { position: absolute; right: 24px; bottom: 76px; border: 0; border-radius: 18px; padding: 8px 14px; background: var(--wa-bar); color: var(--wa-text); box-shadow: 0 2px 6px rgba(0,0,0,.4); cursor: pointer; }
.foot { flex: none; min-height: 62px; display: flex; align-items: center; justify-content: center; padding: 10px 16px; background: var(--wa-bar); color: var(--wa-sub); font-size: 13.5px; text-align: center; }
.welcome { margin: auto; text-align: center; max-width: 420px; padding: 24px; color: var(--wa-sub); }
.welcome img { width: 180px; height: 180px; border-radius: 50%; background: #fff; box-shadow: 0 0 0 6px rgba(0,168,132,.15); }
.welcome h3 { color: var(--wa-text); font-weight: 400; font-size: 28px; margin: 20px 0 8px; }
.lightbox { position: fixed; inset: 0; z-index: 100; background: rgba(11,20,26,.94); display: grid; place-items: center; cursor: zoom-out; padding: 24px; }
.lightbox img { max-width: 100%; max-height: 100%; border-radius: 6px; }
.err { color: var(--bad); }

@media (max-width: 800px) {
  .wa { grid-template-columns: 1fr; height: calc(100vh - 150px); }
  .wa.reading .side { display: none; }
  .wa:not(.reading) .main { display: none; }
  .back { display: block; }
  .botchip { display: none; }
  .msgs { padding: 10px 4%; }
  .bubble { max-width: 85%; }
  .bubble.pic { width: 260px; }
}
</style>
