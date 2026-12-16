<script setup>
// A photo/video in a chat bubble, loaded with the HR login and kept in memory (the chat refreshes every
// few seconds; a picture is fetched only once).
import { ref, watch } from 'vue'
import { api } from '../api'

const cache = new Map()   // src -> Promise<{ url, video }>
const props = defineProps({ src: { type: String, required: true } })
const emit = defineEmits(['open'])
const item = ref(null)
const failed = ref(false)

function get(src) {
  if (!cache.has(src)) {
    cache.set(src, api.blob(src).then((b) => ({ url: URL.createObjectURL(b), video: b.type.startsWith('video/') }))
      .catch((e) => { cache.delete(src); throw e }))
  }
  return cache.get(src)
}
watch(() => props.src, async (src) => {
  item.value = null
  failed.value = false
  try { item.value = await get(src) } catch { failed.value = true }
}, { immediate: true })
</script>

<template>
  <div class="cm">
    <span v-if="failed" class="ph">Photo not available</span>
    <video v-else-if="item && item.video" :src="item.url" controls playsinline preload="metadata" />
    <img v-else-if="item" :src="item.url" alt="" @click="emit('open', item.url)" />
    <span v-else class="ph loading" />
  </div>
</template>

<style scoped>
.cm { border-radius: 6px; overflow: hidden; background: rgba(0, 0, 0, .25); }
img, video { display: block; width: 100%; max-height: 360px; object-fit: cover; }
img { cursor: zoom-in; }
.ph { display: grid; place-items: center; width: 260px; max-width: 100%; height: 180px; color: #8696a0; font-size: 13px; }
.loading { background: linear-gradient(90deg, rgba(255,255,255,.03), rgba(255,255,255,.08), rgba(255,255,255,.03));
  background-size: 200% 100%; animation: shimmer 1.2s infinite; }
@keyframes shimmer { to { background-position: -200% 0; } }
</style>
