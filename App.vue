<script setup>
import { useRouter, useRoute } from 'vue-router'
import { auth, setSession } from './api'
const router = useRouter()
const route = useRoute()
function logout() { setSession('', ''); router.push('/login') }
</script>

<template>
  <div v-if="auth.token && route.path !== '/login'" class="topbar">
    <b class="brand"><span class="logo">&#9673;</span> Face &amp; PPE Attendance</b>
    <nav>
      <router-link to="/detect">Detect &amp; mark</router-link>
      <router-link to="/register">Register people</router-link>
      <router-link to="/attendance">Attendance records</router-link>
    </nav>
    <span class="grow" />
    <span class="muted">HR: {{ auth.username }}</span>
    <button class="ghost" @click="logout">Log out</button>
  </div>
  <main><router-view /></main>
</template>

<style>
.topbar { display:flex; gap:16px; align-items:center; padding:10px 24px; background:rgba(3,15,16,.9); backdrop-filter: blur(6px); border-bottom:1px solid var(--line); position:sticky; top:0; z-index:10; }
.topbar nav { display:flex; gap:6px; }
.topbar nav a { padding:6px 12px; border-radius:6px; color:var(--text); }
.topbar nav a.router-link-active { background:var(--panel); color:var(--acc); }
.grow { flex:1; }
.brand { color:#ccfbf1; } .logo { color:var(--acc); text-shadow:0 0 10px var(--acc); }
main { max-width:1200px; margin:0 auto; padding:24px; }
</style>
