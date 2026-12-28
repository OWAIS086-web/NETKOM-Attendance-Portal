<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api'
import { ask } from '../../dialog'
import { ITEMS, when } from './hse'

const d = ref(null)
const error = ref('')
const note = ref('')
let timer
async function load() {
  try { d.value = await api.get('/api/hse/training'); error.value = '' } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = setInterval(load, 5000) })
onBeforeUnmount(() => clearInterval(timer))
async function importPhotos() {
  try { const r = await api.json('/api/hse/training/import', {}); note.value = r.error || `${r.added} photos queued, ${r.skipped} already there.`; load() } catch (e) { error.value = e.message }
}
async function train() {
  try { await api.json('/api/hse/training/train', {}); note.value = 'Training started…'; load() } catch (e) { error.value = e.message }
}
async function recheck() {
  if (!(await ask({ title: 'Check every photo again?', message: 'All photos are checked again with the newest learned checks. Your reviews are kept. This takes a while (about 5 s per photo).', ok: 'Check again' }))) return
  await api.json('/api/hse/training/recheck', {}); load()
}
const ready = (c) => c.yes + c.no >= d.value.min_examples && Math.min(c.yes, c.no) >= d.value.min_per_class
</script>

<template>
  <div v-if="d">
    <div class="panel">
      <h3>1 · Training photos</h3>
      <p class="muted small">Folder: <code>{{ d.folder }}</code> ({{ d.folder_files }} photos). HSE AI checks each one with its detectors;
        the names written under the photos in the group chat are shown with them.</p>
      <div class="row">
        <button @click="importPhotos">Import the training photos</button>
        <span class="muted">{{ d.photos }} imported · {{ d.by_status.done || 0 }} checked · {{ d.by_status.queued || 0 }} waiting<span v-if="d.by_status.error" class="err"> · {{ d.by_status.error }} errors</span></span>
      </div>
      <div v-if="d.photos" class="prog"><i :style="{ width: ((d.by_status.done || 0) / d.photos) * 100 + '%' }" /></div>
    </div>

    <div class="panel">
      <h3>2 · Your corrections</h3>
      <p class="muted small">On <router-link to="/hse/review">Review & correct</router-link>, set what each worker really wears. Each item needs
        {{ d.min_examples }} reviewed workers, with at least {{ d.min_per_class }} "yes" and {{ d.min_per_class }} "no".</p>
      <table>
        <thead><tr><th>Item</th><th>Yes</th><th>No</th><th>Ready to train</th></tr></thead>
        <tbody>
          <tr v-for="[k, label, ico] in ITEMS" :key="k">
            <td>{{ ico }} {{ label }}</td><td>{{ d.examples[k].yes }}</td><td>{{ d.examples[k].no }}</td>
            <td><span class="badge" :class="ready(d.examples[k]) ? 'ok' : 'warn'">{{ ready(d.examples[k]) ? 'Yes' : 'Not yet' }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="panel">
      <h3>3 · Train HSE AI</h3>
      <p class="muted small">HSE AI learns from your corrections. It holds back 20% of them to test itself, and uses what it learned only when it
        is more accurate than the detectors alone, so training can only make it better. Rehnuma is not changed.</p>
      <div class="row">
        <button :disabled="d.running" @click="train">{{ d.running ? 'Training…' : 'Train now' }}</button>
        <button class="ghost" @click="recheck">Check all photos again</button>
        <span v-if="note" class="ok">{{ note }}</span>
      </div>
      <p v-if="d.error" class="err">Training failed: {{ d.error }}</p>
      <template v-if="d.report">
        <p class="muted small">Last training: {{ when(d.report.trained_at) }}</p>
        <table>
          <thead><tr><th>Item</th><th>Examples</th><th>Detectors alone</th><th>After learning</th><th>Used</th></tr></thead>
          <tbody>
            <tr v-for="[k, label, ico] in ITEMS" :key="k">
              <td>{{ ico }} {{ label }}</td>
              <td>{{ d.report.items[k]?.examples ?? 0 }}</td>
              <td>{{ d.report.items[k]?.detector_accuracy != null ? Math.round(d.report.items[k].detector_accuracy * 100) + '%' : '—' }}</td>
              <td>{{ d.report.items[k]?.learned_accuracy != null ? Math.round(d.report.items[k].learned_accuracy * 100) + '%' : '—' }}</td>
              <td><span class="badge" :class="d.report.items[k]?.used ? 'ok' : 'info'">{{ d.report.items[k]?.used ? 'Learned' : (d.report.items[k]?.note ? 'More examples needed' : 'Detectors') }}</span></td>
            </tr>
          </tbody>
        </table>
      </template>
    </div>
    <p v-if="error" class="err">{{ error }}</p>
  </div>
</template>

<style scoped>
.small { font-size: 13px; }
.prog { height: 8px; background: #071a1c; border-radius: 6px; overflow: hidden; margin-top: 12px; }
.prog i { display: block; height: 100%; background: linear-gradient(90deg, #f59e0b, #fbbf24); transition: width .5s; }
th { text-align: left; color: var(--muted); padding: 6px; } td { padding: 6px; border-top: 1px solid var(--line); }
</style>
