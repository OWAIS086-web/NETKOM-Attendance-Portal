<script setup>
import { useRouter } from 'vue-router'
import { auth, setSession } from '../api'

const router = useRouter()
function logout() { setSession('', ''); router.push('/login') }
</script>

<template>
  <div class="choose">
    <h1>Welcome, {{ auth.username }}</h1>
    <p class="muted">Which module do you want to open?</p>
    <div class="choose-cards">
      <router-link to="/dashboard" class="choose-card reh">
        <div class="choose-ico">🤝</div>
        <h2>Rehnuma</h2>
        <p class="muted">Attendance: WhatsApp bot, check-in / check-out, records, reminders and requests.</p>
        <span class="go">Open Rehnuma →</span>
      </router-link>
      <router-link to="/hse/dashboard" class="choose-card hse">
        <div class="choose-ico">🦺</div>
        <h2>HSE AI</h2>
        <p class="muted">Safety gear check of the photos in the <b>UAE NETKOM HSE PROGRAM</b> group: helmet, safety
          jacket, blue shirt and safety shoes, worker by worker.</p>
        <span class="go">Open HSE AI →</span>
      </router-link>
    </div>
    <button class="ghost" @click="logout">Log out</button>
  </div>
</template>

<style scoped>
.choose { min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 24px; text-align: center; }
.choose-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 340px)); gap: 20px; justify-content: center; margin: 18px 0 24px; width: 100%; }
.choose-card { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; text-align: left; padding: 24px; border-radius: 18px; border: 1px solid var(--line); color: var(--text);
  background: linear-gradient(180deg, rgba(12,34,36,.95), rgba(8,26,28,.95)); transition: transform .15s, border-color .15s, box-shadow .15s; }
.choose-card:hover { transform: translateY(-3px); box-shadow: 0 14px 34px rgba(0,0,0,.35); }
.choose-card.reh:hover { border-color: var(--acc); }
.choose-card.hse:hover { border-color: #f59e0b; }
.choose-card h2 { margin: 4px 0 0; }
.choose-card p { margin: 0; flex: 1; }
.choose-ico { font-size: 34px; }
.go { font-weight: 600; color: var(--acc); }
.hse .go { color: #fbbf24; }
</style>
