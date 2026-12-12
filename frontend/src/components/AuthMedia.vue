<script setup>
// A photo or video from an endpoint that needs the HR login (so a plain <img src> cannot load it).
import { ref, watch, onBeforeUnmount } from 'vue'
import { api } from '../api'

const props = defineProps({ src: { type: String, required: true }, alt: { type: String, default: '' } })
const url = ref('')
const video = ref(false)
const error = ref('')

function release() { if (url.value) URL.revokeObjectURL(url.value); url.value = '' }
async function load() {
  release()
  error.value = ''
  try {
    const blob = await api.blob(props.src)
    video.value = blob.type.startsWith('video/')
    url.value = URL.createObjectURL(blob)
  } catch (e) { error.value = e.message }
}
watch(() => props.src, load, { immediate: true })
onBeforeUnmount(release)
</script>

<template>
  <span v-if="error" class="muted small">{{ error }}</span>
  <video v-else-if="url && video" :src="url" controls playsinline class="media" />
  <img v-else-if="url" :src="url" :alt="alt" class="media" />
  <span v-else class="muted small">Loading…</span>
</template>

<style scoped>
.media { display: block; max-width: 100%; max-height: 70vh; border-radius: 10px; background: #000; }
.small { font-size: 13px; }
</style>
