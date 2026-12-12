<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, setSession } from '../api'
import FaceHologram from '../components/FaceHologram.vue'

const router = useRouter()
const username = ref(localStorage.getItem('lastUser') || '')
const password = ref('')
const remember = ref(true)
const show = ref(false)
const error = ref('')
const info = ref('')
const busy = ref(false)
// Set when the account still has the default password: a new one must be chosen first.
const pending = ref(null)
const newPw = ref('')
const newPw2 = ref('')

async function submit() {
  error.value = info.value = ''
  busy.value = true
  try {
    const r = await api.json('/api/auth/login', { username: username.value.trim(), password: password.value })
    if (r.must_change_password) {
      pending.value = r
      return
    }
    setSession(r.token, r.username, remember.value)
    router.push('/dashboard')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function changePassword() {
  error.value = ''
  if (newPw.value !== newPw2.value) {
    error.value = 'The two new passwords do not match'
    return
  }
  busy.value = true
  try {
    // Sent with the restricted token from the login above (it is not stored as the session).
    const res = await fetch('/api/auth/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${pending.value.token}` },
      body: JSON.stringify({ current_password: password.value, new_password: newPw.value }),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not change the password')
    setSession(body.token, body.username, remember.value)
    router.push('/dashboard')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="bg-glow" />
    <form v-if="pending" class="card" @submit.prevent="changePassword">
      <div class="holo-wrap"><FaceHologram :size="170" /></div>
      <h1><span class="nk">NETKOM</span> Set a new password</h1>
      <p class="sub">This account still uses the default password. Choose a new one (at least 10 characters).</p>
      <label class="field">
        <svg viewBox="0 0 24 24"><path d="M17 9V7a5 5 0 0 0-10 0v2H5v12h14V9h-2ZM9 7a3 3 0 0 1 6 0v2H9V7Z" /></svg>
        <input v-model="newPw" type="password" placeholder="New password" autocomplete="new-password" minlength="10" required />
      </label>
      <label class="field">
        <svg viewBox="0 0 24 24"><path d="M17 9V7a5 5 0 0 0-10 0v2H5v12h14V9h-2ZM9 7a3 3 0 0 1 6 0v2H9V7Z" /></svg>
        <input v-model="newPw2" type="password" placeholder="Repeat new password" autocomplete="new-password" minlength="10" required />
      </label>
      <button class="login-btn" :disabled="busy">{{ busy ? 'Saving…' : 'Save and continue' }}</button>
      <p v-if="error" class="err">{{ error }}</p>
    </form>
    <form v-else class="card" @submit.prevent="submit">
      <div class="holo-wrap"><FaceHologram :size="170" /></div>
      <h1><span class="nk">NETKOM</span> Attendance Portal</h1>
      <p class="sub">HR portal · authorised staff only</p>

      <label class="field">
        <svg viewBox="0 0 24 24"><path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm0 2c-4 0-8 2-8 5v1h16v-1c0-3-4-5-8-5Z" /></svg>
        <input v-model="username" placeholder="User ID" autocomplete="username" required />
      </label>
      <label class="field">
        <svg viewBox="0 0 24 24"><path d="M17 9V7a5 5 0 0 0-10 0v2H5v12h14V9h-2ZM9 7a3 3 0 0 1 6 0v2H9V7Z" /></svg>
        <input v-model="password" :type="show ? 'text' : 'password'" placeholder="Password" autocomplete="current-password" required />
        <button type="button" class="eye" :aria-label="show ? 'Hide password' : 'Show password'" @click="show = !show">
          <svg viewBox="0 0 24 24"><path d="M12 5C6 5 2 12 2 12s4 7 10 7 10-7 10-7-4-7-10-7Zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8Z" />
            <path v-if="!show" d="M3 3l18 18" stroke="currentColor" stroke-width="2" /></svg>
        </button>
      </label>

      <div class="opts">
        <label class="check"><input v-model="remember" type="checkbox" /> Remember me</label>
        <a href="#" @click.prevent="info = 'Ask your system administrator to reset your HR password.'">Forgot password?</a>
      </div>

      <button class="login-btn" :disabled="busy">{{ busy ? 'Verifying…' : 'Login' }}</button>
      <p v-if="error" class="err">{{ error }}</p>
      <p v-if="info" class="muted">{{ info }}</p>
    </form>
  </div>
</template>

<style scoped>
.login-page { min-height: 100vh; display: grid; place-items: center; padding: 24px; position: relative; overflow: hidden;
  background: radial-gradient(ellipse at 50% 20%, #0f3b3a 0%, #071a1c 55%, #030b0c 100%); }
.bg-glow { position: absolute; inset: 0; pointer-events: none;
  background-image: linear-gradient(rgba(45,212,191,.06) 1px, transparent 1px), linear-gradient(90deg, rgba(45,212,191,.06) 1px, transparent 1px);
  background-size: 36px 36px; mask-image: radial-gradient(ellipse at center, #000 30%, transparent 75%); }
.card { position: relative; width: 100%; max-width: 380px; display: flex; flex-direction: column; gap: 14px; text-align: center; }
.holo-wrap { display: flex; justify-content: center; margin-bottom: 4px; }
.nk { letter-spacing: 4px; color: #5eead4; display: block; font-size: 30px; font-weight: 800; text-shadow: 0 0 18px rgba(45,212,191,.5); }
h1 { font-size: 18px; margin: 0; color: #ccfbf1; letter-spacing: .5px; }
.sub { margin: -8px 0 10px; color: #5eaaa3; font-size: 13px; }
.field { display: flex; align-items: center; gap: 10px; background: rgba(13,47,48,.75); border: 1px solid #1f5654; border-radius: 12px; padding: 0 14px; transition: border-color .2s, box-shadow .2s; }
.field:focus-within { border-color: #2dd4bf; box-shadow: 0 0 0 3px rgba(45,212,191,.15); }
.field svg { width: 18px; height: 18px; fill: #5eaaa3; flex: none; }
.field input { flex: 1; background: transparent; border: 0; padding: 14px 0; color: #e6fffb; font-size: 15px; outline: none; }
.field input::placeholder { color: #5f8c88; }
.eye { background: none; border: 0; padding: 4px; color: #5eaaa3; display: flex; }
.eye svg { stroke: #5eaaa3; }
.opts { display: flex; justify-content: space-between; align-items: center; font-size: 13px; }
.check { display: flex; align-items: center; gap: 6px; color: #b6d8d4; cursor: pointer; }
.check input { accent-color: #2dd4bf; width: 16px; height: 16px; }
.opts a { color: #99f6e4; }
.login-btn { margin-top: 8px; padding: 14px; border-radius: 14px; font-size: 16px; color: #042f2e;
  background: linear-gradient(180deg, #5eead4, #14b8a6); box-shadow: 0 8px 24px rgba(20,184,166,.35); }
.login-btn:hover:not(:disabled) { filter: brightness(1.08); }
</style>
