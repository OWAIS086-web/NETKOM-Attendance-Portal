<script setup>
import { ref, computed } from 'vue'
import { api } from '../api'

const emit = defineEmits(['done'])
const files = ref([])
const busy = ref(false)
const error = ref('')
const report = ref(null)
const filter = ref('all')
const zipInput = ref(null)
const dirInput = ref(null)
const location = ref('inside')

const IMG = /\.(jpe?g|png|webp)$/i
function pick(e) {
  const list = [...e.target.files].filter((f) => IMG.test(f.name) || /\.zip$/i.test(f.name))
  files.value = list
  report.value = null
  error.value = list.length ? '' : 'No images or zip files found in that selection.'
  e.target.value = ''
}
const totalMB = computed(() => (files.value.reduce((s, f) => s + f.size, 0) / 1048576).toFixed(1))
const rows = computed(() => !report.value ? [] :
  filter.value === 'all' ? report.value.results : report.value.results.filter((r) => r.status === filter.value))

async function upload() {
  if (!files.value.length) return
  busy.value = true
  error.value = ''
  report.value = null
  try {
    const fd = new FormData()
    for (const f of files.value) fd.append('files', f, f.name)
    fd.append('work_location', location.value)
    report.value = await api.form('/api/register/bulk', fd)
    filter.value = report.value.summary.failed ? 'failed' : 'all'
    files.value = []
    emit('done')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="panel bulk">
    <h3>Bulk register</h3>
    <p class="muted">
      Upload a <b>.zip</b> or a whole <b>folder</b> of photos. Each file must be named
      <code>Name_Surname-EmployeeID.jpg</code>, e.g. <code>Aamir_Shehzad-20023058796914.jpg</code>
      (name before the first “-”, ID after it). People whose ID already exists get the photo added as an extra face sample.
    </p>
    <div class="bulk-actions">
      <button class="ghost" :disabled="busy" @click="zipInput.click()">Choose zip / images</button>
      <button class="ghost" :disabled="busy" @click="dirInput.click()">Choose folder</button>
      <input ref="zipInput" type="file" accept=".zip,image/*" multiple hidden @change="pick" />
      <input ref="dirInput" type="file" webkitdirectory directory multiple hidden @change="pick" />
      <span v-if="files.length" class="muted">{{ files.length }} file{{ files.length > 1 ? 's' : '' }} · {{ totalMB }} MB</span>
      <label class="muted">Everyone in this upload works at
        <select v-model="location" :disabled="busy">
          <option value="inside">Office (face only)</option>
          <option value="outside">Site (face + PPE)</option>
        </select>
      </label>
      <button :disabled="busy || !files.length" @click="upload">
        <template v-if="busy"><span class="spin" /> Registering… this can take a few minutes</template>
        <template v-else>Register all</template>
      </button>
    </div>
    <p v-if="error" class="err">{{ error }}</p>

    <template v-if="report">
      <div class="bulk-summary">
        <span class="badge ok">{{ report.summary.created }} new</span>
        <span class="badge info">{{ report.summary.updated }} updated</span>
        <span class="badge" :class="report.summary.failed ? 'bad' : 'info'">{{ report.summary.failed }} failed</span>
        <span class="muted">{{ report.summary.people_total }} people registered in total</span>
        <span class="grow" />
        <select v-model="filter">
          <option value="all">All files</option>
          <option value="failed">Failed only</option>
          <option value="created">New only</option>
          <option value="updated">Updated only</option>
        </select>
      </div>
      <div class="bulk-table">
        <table>
          <thead><tr><th>File</th><th>Name</th><th>Employee ID</th><th>Result</th></tr></thead>
          <tbody>
            <tr v-for="r in rows" :key="r.file">
              <td class="muted">{{ r.file }}</td>
              <td>{{ r.name || '—' }}</td>
              <td>{{ r.employee_code || '—' }}</td>
              <td>
                <span class="badge" :class="r.status === 'failed' ? 'bad' : r.status === 'created' ? 'ok' : 'info'">{{ r.status }}</span>
                <span v-if="r.detail" class="muted"> {{ r.detail }}</span>
              </td>
            </tr>
            <tr v-if="!rows.length"><td colspan="4" class="muted">Nothing to show.</td></tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.bulk { margin-bottom: 16px; }
.bulk-actions, .bulk-summary { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 12px; }
.bulk-summary .grow { flex: 1; }
.bulk-table { max-height: 360px; overflow: auto; margin-top: 10px; }
.bulk-table td { padding: 5px 8px; vertical-align: top; }
.spin { display: inline-block; width: 12px; height: 12px; border: 2px solid currentColor; border-right-color: transparent; border-radius: 50%; animation: bspin .8s linear infinite; vertical-align: -2px; }
@keyframes bspin { to { transform: rotate(360deg); } }
code { background: #071a1c; padding: 1px 6px; border-radius: 6px; }
</style>
