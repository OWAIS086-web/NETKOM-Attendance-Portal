<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { auth, setSession } from './api'
import ConfirmDialog from './components/ConfirmDialog.vue'

const router = useRouter()
const route = useRoute()
const drawer = ref(false)
watch(() => route.path, () => (drawer.value = false))

const NAV = [
  { to: '/dashboard', label: 'Dashboard', short: 'Home', icon: 'M3 13h8V3H3v10Zm0 8h8v-6H3v6Zm10 0h8V11h-8v10Zm0-18v6h8V3h-8Z' },
  { to: '/detect', label: 'Detect & mark', short: 'Detect', icon: 'M4 4h4V2H2v6h2V4Zm16 0v4h2V2h-6v2h4ZM4 16H2v6h6v-2H4v-4Zm16 4h-4v2h6v-6h-2v4ZM12 7a4 4 0 1 0 0 8 4 4 0 0 0 0-8Zm-6 11c0-2.2 2.7-3.5 6-3.5s6 1.3 6 3.5v1H6v-1Z' },
  { to: '/register', label: 'Register people', short: 'Register', icon: 'M15 12a4 4 0 1 0-4-4 4 4 0 0 0 4 4Zm0 2c-2.7 0-8 1.3-8 4v2h16v-2c0-2.7-5.3-4-8-4ZM6 10V7H4v3H1v2h3v3h2v-3h3v-2H6Z' },
  { to: '/attendance', label: 'Attendance records', short: 'Records', icon: 'M19 4h-1V2h-2v2H8V2H6v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Zm0 16H5V9h14v11ZM7 11h5v5H7v-5Z' },
  { to: '/missing', label: 'Missing attendance', short: 'Missing', tab: false, icon: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 15h-2v-2h2v2Zm0-4h-2V7h2v6Z' },
  { to: '/contacts', label: 'Saved contacts', short: 'Contacts', tab: false, icon: 'M20 0H4v2h16V0ZM4 24h16v-2H4v2ZM20 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Zm-8 2.75A2.25 2.25 0 1 1 9.75 9 2.25 2.25 0 0 1 12 6.75ZM17 17H7v-1.5c0-1.67 3.33-2.5 5-2.5s5 .83 5 2.5V17Z' },
  { to: '/ppe', label: 'PPE report', short: 'PPE', tab: false, icon: 'M12 2 4 5v6c0 5 3.4 9.7 8 11 4.6-1.3 8-6 8-11V5l-8-3Zm-1.5 14.5-4-4 1.4-1.4 2.6 2.6 5.6-5.6 1.4 1.4-7 7Z' },
  { to: '/settings', label: 'Settings', short: 'Settings', tab: false, icon: 'M19.4 13a7.7 7.7 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7 7 0 0 0-1.7-1L15 3h-4l-.3 2.9a7 7 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.7 7.7 0 0 0 0 2l-2.1 1.6 2 3.5 2.5-1a7 7 0 0 0 1.7 1L11 21h4l.3-2.9a7 7 0 0 0 1.7-1l2.5 1 2-3.5-2.1-1.6ZM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7Z' },
  { to: '/whatsapp', label: 'WhatsApp bot', short: 'WhatsApp', icon: 'M12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2Zm5.2 13.9c-.2.6-1.3 1.2-1.8 1.2-.5.1-1 .2-3.3-.7-2.8-1.2-4.6-4-4.7-4.2-.1-.2-1.1-1.5-1.1-2.8s.7-2 1-2.3c.2-.3.5-.3.7-.3h.5c.2 0 .4 0 .6.5l.8 2c.1.2.1.4 0 .5l-.4.6-.4.4c-.1.2-.3.3-.1.6.2.3.8 1.3 1.7 2.1 1.2 1 2.1 1.3 2.4 1.5.3.1.5.1.6-.1l.9-1.1c.2-.2.4-.2.6-.1l1.9.9c.3.1.5.2.5.3.1.2.1.8-.1 1.3Z' },
]
NAV.splice(NAV.length - 1, 0, { to: '/group', label: 'WhatsApp group', short: 'Group', icon: 'M16 11a3 3 0 1 0-3-3 3 3 0 0 0 3 3Zm-8 0a3 3 0 1 0-3-3 3 3 0 0 0 3 3Zm0 2c-2.3 0-7 1.2-7 3.5V19h14v-2.5C15 14.2 10.3 13 8 13Zm8 0c-.3 0-.6 0-1 .1a4.2 4.2 0 0 1 2 3.4V19h6v-2.5c0-2.3-4.7-3.5-7-3.5Z' })
NAV.splice(NAV.length - 1, 0, { to: '/chats', label: 'Chats', short: 'Chats', icon: 'M20 2H4a2 2 0 0 0-2 2v18l4-4h14a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2Zm-3 11H7v-2h10v2Zm0-4H7V7h10v2Z' })
NAV.splice(NAV.length - 1, 0, { to: '/requests', label: 'Requests', short: 'Requests', tab: false, icon: 'M19 3h-4.2a3 3 0 0 0-5.6 0H5a2 2 0 0 0-2 2v15a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2Zm-7 0a1 1 0 1 1 0 2 1 1 0 0 1 0-2Zm-2 15-4-4 1.4-1.4 2.6 2.6 6.6-6.6L18 10l-8 8Z' })
// HSE AI has its own menu: the attendance (Rehnuma) pages are not shown while you are in HSE, and the other way round.
const HSE_NAV = [
  { to: '/hse/dashboard', label: 'HSE dashboard', short: 'Home', icon: NAV[0].icon },
  { to: '/hse/present', label: 'Present today', short: 'Present', icon: 'M19 4h-1V2h-2v2H8V2H6v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Zm0 16H5V9h14v11Zm-8.5-2.5-3.5-3.5 1.4-1.4 2.1 2.1 4.6-4.6 1.4 1.4-6 6Z' },
  { to: '/hse/photos', label: 'Site photos', short: 'Photos', icon: 'M21 19V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2ZM8.5 13.5l2.5 3 3.5-4.5 4.5 6H5l3.5-4.5Z' },
  { to: '/hse/test', label: 'Test a photo', short: 'Test', icon: NAV[1].icon },
  { to: '/hse/register', label: 'Register workers', short: 'Register', icon: NAV[2].icon },
  { to: '/hse/whatsapp', label: 'HSE WhatsApp', short: 'WhatsApp', tab: false, icon: NAV[NAV.length - 1].icon },
]
const inHse = computed(() => route.path.startsWith('/hse'))
const menu = computed(() => (inHse.value ? HSE_NAV : NAV))
const title = () => menu.value.find((n) => route.path.startsWith(n.to))?.label || ''
function logout() { setSession('', ''); router.push('/login') }
</script>

<template>
  <div v-if="auth.token && route.path !== '/login' && !route.meta.bare" class="app-shell" :class="{ hse: inHse }">
    <!-- Sidebar (desktop) / drawer (tablet & mobile) -->
    <aside class="app-side" :class="{ open: drawer }">
      <div class="app-brand">
        <div class="app-mark"><span>{{ inHse ? 'H' : 'N' }}</span></div>
        <div v-if="inHse"><b>HSE AI</b><small>Safety gear check</small></div>
        <div v-else><b>NETKOM</b><small>Rehnuma · Attendance</small></div>
      </div>
      <nav>
        <router-link v-for="n in menu" :key="n.to" :to="n.to">
          <svg viewBox="0 0 24 24"><path :d="n.icon" /></svg><span>{{ n.label }}</span>
        </router-link>
        <router-link to="/choose" class="app-switch">
          <svg viewBox="0 0 24 24"><path d="M7 7h11l-3-3 1.4-1.4L21.8 8l-5.4 5.4L15 12l3-3H7V7Zm10 10H6l3 3-1.4 1.4L2.2 16l5.4-5.4L9 12l-3 3h11v2Z" /></svg>
          <span>Switch to {{ inHse ? 'Rehnuma' : 'HSE AI' }}</span>
        </router-link>
      </nav>
      <div class="app-user">
        <div class="app-avatar">{{ auth.username.slice(0, 1).toUpperCase() }}</div>
        <div class="app-who"><b>{{ auth.username }}</b><small>HR administrator</small></div>
        <button class="ghost icon" title="Log out" @click="logout">
          <svg viewBox="0 0 24 24"><path d="M16 17v-3H9v-4h7V7l5 5-5 5ZM14 2a2 2 0 0 1 2 2v2h-2V4H5v16h9v-2h2v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9Z" /></svg>
        </button>
      </div>
    </aside>
    <div v-if="drawer" class="app-scrim" @click="drawer = false" />

    <div class="app-content">
      <header class="app-top">
        <button class="ghost icon app-burger" aria-label="Menu" @click="drawer = true">
          <svg viewBox="0 0 24 24"><path d="M3 6h18v2H3V6Zm0 5h18v2H3v-2Zm0 5h18v2H3v-2Z" /></svg>
        </button>
        <div class="app-crumb"><span class="muted">NETKOM /</span> {{ title() }}</div>
        <span class="app-grow" />
        <span class="app-live"><i /> System online</span>
      </header>
      <main><router-view v-slot="{ Component }"><transition name="page" mode="out-in"><component :is="Component" /></transition></router-view></main>
    </div>

    <!-- Bottom tabs (mobile) -->
    <nav class="app-tabs">
      <router-link v-for="n in menu.filter((x) => x.tab !== false)" :key="n.to" :to="n.to">
        <svg viewBox="0 0 24 24"><path :d="n.icon" /></svg><span>{{ n.short }}</span>
      </router-link>
    </nav>
  </div>
  <router-view v-else />
  <ConfirmDialog />
</template>

<style>
.app-shell { display: flex; min-height: 100vh; }
.app-switch { margin-top: auto; border-top: 1px solid var(--line); border-radius: 0 !important; padding-top: 14px !important; }
.app-shell.hse .app-mark { background: linear-gradient(135deg, #fbbf24, #f97316) !important; }
.app-side { width: 250px; flex: none; position: sticky; top: 0; height: 100vh; display: flex; flex-direction: column; gap: 18px; padding: 20px 14px;
  background: linear-gradient(180deg, rgba(5,24,26,.97), rgba(3,14,15,.97)); border-right: 1px solid var(--line); z-index: 40; }
.app-brand { display: flex; align-items: center; gap: 12px; padding: 0 6px 10px; border-bottom: 1px solid var(--line); }
.app-brand b { display: block; font-size: 18px; letter-spacing: 3px; color: #ccfbf1; }
.app-brand small { color: var(--muted); font-size: 12px; letter-spacing: .5px; }
.app-mark { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; position: relative;
  background: conic-gradient(from 0deg, #2dd4bf, #0e7490, #2dd4bf); animation: markspin 6s linear infinite; }
.app-mark span { position: absolute; inset: 2px; border-radius: 10px; background: #062022; display: grid; place-items: center; font-weight: 800; color: #5eead4; animation: markspin 6s linear infinite reverse; }
@keyframes markspin { to { transform: rotate(360deg); } }
.app-side nav { display: flex; flex-direction: column; gap: 4px; flex: 1; }
.app-side nav a { display: flex; align-items: center; gap: 12px; padding: 11px 12px; border-radius: 12px; color: #b6d8d4; position: relative; transition: background .2s, color .2s; }
.app-side nav a svg { width: 20px; height: 20px; fill: currentColor; flex: none; }
.app-side nav a:hover { background: rgba(45,212,191,.07); color: #e6fffb; }
.app-side nav a.router-link-active { background: linear-gradient(90deg, rgba(45,212,191,.18), rgba(45,212,191,.04)); color: #5eead4; }
.app-side nav a.router-link-active::before { content: ''; position: absolute; left: -14px; top: 8px; bottom: 8px; width: 3px; border-radius: 3px; background: #2dd4bf; box-shadow: 0 0 10px #2dd4bf; }
.app-user { display: flex; align-items: center; gap: 10px; padding: 12px 8px 0; border-top: 1px solid var(--line); }
.app-user .app-who { flex: 1; min-width: 0; } .app-user .app-who b { display: block; overflow: hidden; text-overflow: ellipsis; } .app-user small { color: var(--muted); font-size: 12px; }
.app-avatar { width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center; background: #134e4a; color: #99f6e4; font-weight: 700; flex: none; }
button.icon { padding: 8px; display: grid; place-items: center; border-radius: 10px; }
button.icon svg { width: 20px; height: 20px; fill: currentColor; }

.app-content { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.app-top { position: sticky; top: 0; z-index: 30; display: flex; align-items: center; gap: 12px; padding: 12px 28px;
  background: rgba(4,18,20,.8); backdrop-filter: blur(10px); border-bottom: 1px solid var(--line); }
.app-crumb { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.app-grow { flex: 1; }
.app-live { font-size: 12px; color: #86efac; display: flex; align-items: center; gap: 6px; white-space: nowrap; }
.app-live i { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 0 0 rgba(34,197,94,.6); animation: ping 2s infinite; }
@keyframes ping { 70% { box-shadow: 0 0 0 8px rgba(34,197,94,0); } 100% { box-shadow: 0 0 0 0 rgba(34,197,94,0); } }
button.app-burger { display: none; }
main { width: 100%; max-width: 1280px; margin: 0 auto; padding: 24px 28px 40px; }
.page-enter-active, .page-leave-active { transition: opacity .22s, transform .22s; }
.page-enter-from { opacity: 0; transform: translateY(10px); } .page-leave-to { opacity: 0; transform: translateY(-6px); }
.app-scrim { display: none; }
.app-tabs { display: none; }

/* Tablet: sidebar becomes a slide-in drawer */
@media (max-width: 1024px) {
  .app-side { position: fixed; left: 0; top: 0; bottom: 0; transform: translateX(-105%); transition: transform .28s ease; box-shadow: 20px 0 40px rgba(0,0,0,.4); }
  .app-side.open { transform: none; }
  .app-scrim { display: block; position: fixed; inset: 0; background: rgba(0,0,0,.5); z-index: 35; animation: fade .2s; }
  button.app-burger { display: grid; }
  .app-top { padding: 10px 16px; }
  main { padding: 18px 16px 32px; }
}
/* Phone: bottom tab bar */
@media (max-width: 640px) {
  .app-live { display: none; }
  main { padding: 14px 12px 96px; }
  .app-tabs { display: flex; position: fixed; left: 0; right: 0; bottom: 0; z-index: 30; padding: 6px 4px calc(6px + env(safe-area-inset-bottom));
    background: rgba(4,18,20,.95); backdrop-filter: blur(10px); border-top: 1px solid var(--line); }
  .app-tabs a { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px; padding: 6px 0; font-size: 11px; color: var(--muted); border-radius: 10px; }
  .app-tabs a svg { width: 22px; height: 22px; fill: currentColor; }
  .app-tabs a.router-link-active { color: #5eead4; background: rgba(45,212,191,.1); }
}
@keyframes fade { from { opacity: 0; } }
</style>
