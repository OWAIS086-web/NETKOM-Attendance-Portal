import { reactive } from 'vue'

// "Remember me" keeps the session in localStorage; otherwise it ends when the tab closes.
const stored = (k) => localStorage.getItem(k) || sessionStorage.getItem(k) || ''

export const auth = reactive({ token: stored('token'), username: stored('username') })

export function setSession(token, username, remember = true) {
  auth.token = token
  auth.username = username
  for (const s of [localStorage, sessionStorage]) {
    s.removeItem('token')
    s.removeItem('username')
  }
  if (token) {
    const s = remember ? localStorage : sessionStorage
    s.setItem('token', token)
    s.setItem('username', username)
  }
  if (remember && username) localStorage.setItem('lastUser', username)
}

async function request(url, opts = {}) {
  const headers = { ...(opts.headers || {}) }
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`
  const res = await fetch(url, { ...opts, headers })
  if (res.status === 401 && auth.token) {
    setSession('', '')
    window.location.href = '/login'
    throw new Error('Session expired')
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    const d = body.detail
    if (res.status === 403 && d === 'password_change_required') {
      // Logged in with the default password: back to the login page to set a new one.
      setSession('', '')
      window.location.href = '/login'
      throw new Error('Please set a new password')
    }
    throw new Error(typeof d === 'string' ? d : res.status === 422 ? 'Invalid input' : `Request failed (${res.status})`)
  }
  return res
}

export const api = {
  get: async (url) => (await request(url)).json(),
  del: async (url) => (await request(url, { method: 'DELETE' })).json(),
  json: async (url, body) =>
    (await request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json(),
  put: async (url, body) =>
    (await request(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json(),
  form: async (url, fd) => (await request(url, { method: 'POST', body: fd })).json(),
  blob: async (url) => (await request(url)).blob(),
}

// Where an attendance record came from: a WhatsApp number, a device name or an IP address.
export const sourceLabel = (s) => (s && s.startsWith('WA ') ? 'WhatsApp ' + s.slice(3) : s === 'image' ? 'Web upload' : s === 'manual' ? 'Manual (HR)' : s || '')
export const ymd = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

// Download a file from an authenticated endpoint (CSV / Excel).
export async function download(url, filename) {
  const blob = await api.blob(url)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const PPE_ITEMS = [
  { key: 'helmet', label: 'Helmet' },
  { key: 'safety_jacket', label: 'Safety jacket' },
  { key: 'blue_shirt', label: 'Blue shirt' },
  { key: 'safety_shoes', label: 'Safety shoes' },
]
export const PROOFS = { video: 'Video selfie (head turn)', photo: 'Photo (crew photo allowed)' }
export const hm = (min) => (min == null ? '' : `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, '0')}m`)
