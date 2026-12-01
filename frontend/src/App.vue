<script setup>
import { ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { auth, setSession } from './api'

const router = useRouter()
const route = useRoute()
const drawer = ref(false)
watch(() => route.path, () => (drawer.value = false))

const NAV = [
  { to: '/dashboard', label: 'Dashboard', short: 'Home', icon: 'M3 13h8V3H3v10Zm0 8h8v-6H3v6Zm10 0h8V11h-8v10Zm0-18v6h8V3h-8Z' },
  { to: '/detect', label: 'Detect & mark', short: 'Detect', icon: 'M4 4h4V2H2v6h2V4Zm16 0v4h2V2h-6v2h4ZM4 16H2v6h6v-2H4v-4Zm16 4h-4v2h6v-6h-2v4ZM12 7a4 4 0 1 0 0 8 4 4 0 0 0 0-8Zm-6 11c0-2.2 2.7-3.5 6-3.5s6 1.3 6 3.5v1H6v-1Z' },
  { to: '/register', label: 'Register people', short: 'Register', icon: 'M15 12a4 4 0 1 0-4-4 4 4 0 0 0 4 4Zm0 2c-2.7 0-8 1.3-8 4v2h16v-2c0-2.7-5.3-4-8-4ZM6 10V7H4v3H1v2h3v3h2v-3h3v-2H6Z' },
  { to: '/attendance', label: 'Attendance records', short: 'Records', icon: 'M19 4h-1V2h-2v2H8V2H6v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Zm0 16H5V9h14v11ZM7 11h5v5H7v-5Z' },
]
const title = () => NAV.find((n) => route.path.startsWith(n.to))?.label || ''
function logout() { setSession('', ''); router.push('/login') }
</script>

<template>
  <div v-if="auth.token && route.path !== '/login'" class="shell">
    <!-- Sidebar (desktop) / drawer (tablet & mobile) -->
    <aside class="side" :class="{ open: drawer }">
      <div class="brand">
        <div class="mark"><span>N</span></div>
        <div><b>NETKOM</b><small>Attendance Portal</small></div>
      </div>
      <nav>
        <router-link v-for="n in NAV" :key="n.to" :to="n.to">
          <svg viewBox="0 0 24 24"><path :d="n.icon" /></svg><span>{{ n.label }}</span>
        </router-link>
      </nav>
      <div class="user">
        <div class="avatar">{{ auth.username.slice(0, 1).toUpperCase() }}</div>
        <div class="who"><b>{{ auth.username }}</b><small>HR administrator</small></div>
        <button class="ghost icon" title="Log out" @click="logout">
          <svg viewBox="0 0 24 24"><path d="M16 17v-3H9v-4h7V7l5 5-5 5ZM14 2a2 2 0 0 1 2 2v2h-2V4H5v16h9v-2h2v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9Z" /></svg>
        </button>
      </div>
    </aside>
    <div v-if="drawer" class="scrim" @click="drawer = false" />

    <div class="content">
      <header class="top">
        <button class="ghost icon burger" aria-label="Menu" @click="drawer = true">
          <svg viewBox="0 0 24 24"><path d="M3 6h18v2H3V6Zm0 5h18v2H3v-2Zm0 5h18v2H3v-2Z" /></svg>
        </button>
        <div class="crumb"><span class="muted">NETKOM /</span> {{ title() }}</div>
        <span class="grow" />
        <span class="live"><i /> System online</span>
      </header>
      <main><router-view v-slot="{ Component }"><transition name="page" mode="out-in"><component :is="Component" /></transition></router-view></main>
    </div>

    <!-- Bottom tabs (mobile) -->
    <nav class="tabs">
      <router-link v-for="n in NAV" :key="n.to" :to="n.to">
        <svg viewBox="0 0 24 24"><path :d="n.icon" /></svg><span>{{ n.short }}</span>
      </router-link>
    </nav>
  </div>
  <router-view v-else />
</template>

<style>
.shell { display: flex; min-height: 100vh; }
.side { width: 250px; flex: none; position: sticky; top: 0; height: 100vh; display: flex; flex-direction: column; gap: 18px; padding: 20px 14px;
  background: linear-gradient(180deg, rgba(5,24,26,.97), rgba(3,14,15,.97)); border-right: 1px solid var(--line); z-index: 40; }
.brand { display: flex; align-items: center; gap: 12px; padding: 0 6px 10px; border-bottom: 1px solid var(--line); }
.brand b { display: block; font-size: 18px; letter-spacing: 3px; color: #ccfbf1; }
.brand small { color: var(--muted); font-size: 12px; letter-spacing: .5px; }
.mark { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; position: relative;
  background: conic-gradient(from 0deg, #2dd4bf, #0e7490, #2dd4bf); animation: markspin 6s linear infinite; }
.mark span { position: absolute; inset: 2px; border-radius: 10px; background: #062022; display: grid; place-items: center; font-weight: 800; color: #5eead4; animation: markspin 6s linear infinite reverse; }
@keyframes markspin { to { transform: rotate(360deg); } }
.side nav { display: flex; flex-direction: column; gap: 4px; flex: 1; }
.side nav a { display: flex; align-items: center; gap: 12px; padding: 11px 12px; border-radius: 12px; color: #b6d8d4; position: relative; transition: background .2s, color .2s; }
.side nav a svg { width: 20px; height: 20px; fill: currentColor; flex: none; }
.side nav a:hover { background: rgba(45,212,191,.07); color: #e6fffb; }
.side nav a.router-link-active { background: linear-gradient(90deg, rgba(45,212,191,.18), rgba(45,212,191,.04)); color: #5eead4; }
.side nav a.router-link-active::before { content: ''; position: absolute; left: -14px; top: 8px; bottom: 8px; width: 3px; border-radius: 3px; background: #2dd4bf; box-shadow: 0 0 10px #2dd4bf; }
.user { display: flex; align-items: center; gap: 10px; padding: 12px 8px 0; border-top: 1px solid var(--line); }
.user .who { flex: 1; min-width: 0; } .user .who b { display: block; overflow: hidden; text-overflow: ellipsis; } .user small { color: var(--muted); font-size: 12px; }
.avatar { width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center; background: #134e4a; color: #99f6e4; font-weight: 700; flex: none; }
button.icon { padding: 8px; display: grid; place-items: center; border-radius: 10px; }
button.icon svg { width: 20px; height: 20px; fill: currentColor; }

.content { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.top { position: sticky; top: 0; z-index: 30; display: flex; align-items: center; gap: 12px; padding: 12px 28px;
  background: rgba(4,18,20,.8); backdrop-filter: blur(10px); border-bottom: 1px solid var(--line); }
.crumb { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.grow { flex: 1; }
.live { font-size: 12px; color: #86efac; display: flex; align-items: center; gap: 6px; white-space: nowrap; }
.live i { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 0 0 rgba(34,197,94,.6); animation: ping 2s infinite; }
@keyframes ping { 70% { box-shadow: 0 0 0 8px rgba(34,197,94,0); } 100% { box-shadow: 0 0 0 0 rgba(34,197,94,0); } }
.burger { display: none; }
main { width: 100%; max-width: 1280px; margin: 0 auto; padding: 24px 28px 40px; }
.page-enter-active, .page-leave-active { transition: opacity .22s, transform .22s; }
.page-enter-from { opacity: 0; transform: translateY(10px); } .page-leave-to { opacity: 0; transform: translateY(-6px); }
.scrim { display: none; }
.tabs { display: none; }

/* Tablet: sidebar becomes a slide-in drawer */
@media (max-width: 1024px) {
  .side { position: fixed; left: 0; top: 0; bottom: 0; transform: translateX(-105%); transition: transform .28s ease; box-shadow: 20px 0 40px rgba(0,0,0,.4); }
  .side.open { transform: none; }
  .scrim { display: block; position: fixed; inset: 0; background: rgba(0,0,0,.5); z-index: 35; animation: fade .2s; }
  .burger { display: grid; }
  .top { padding: 10px 16px; }
  main { padding: 18px 16px 32px; }
}
/* Phone: bottom tab bar */
@media (max-width: 640px) {
  .live { display: none; }
  main { padding: 14px 12px 96px; }
  .tabs { display: flex; position: fixed; left: 0; right: 0; bottom: 0; z-index: 30; padding: 6px 4px calc(6px + env(safe-area-inset-bottom));
    background: rgba(4,18,20,.95); backdrop-filter: blur(10px); border-top: 1px solid var(--line); }
  .tabs a { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px; padding: 6px 0; font-size: 11px; color: var(--muted); border-radius: 10px; }
  .tabs a svg { width: 22px; height: 22px; fill: currentColor; }
  .tabs a.router-link-active { color: #5eead4; background: rgba(45,212,191,.1); }
}
@keyframes fade { from { opacity: 0; } }
</style>
