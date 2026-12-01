<script setup>
// Face thumbnail loaded with the HR token (img tags can't send auth headers). Falls back to initials.
import { ref, watch, onBeforeUnmount } from 'vue'
import { api } from '../api'

const props = defineProps({ id: Number, name: { type: String, default: '' }, hasPhoto: Boolean, size: { type: Number, default: 48 }, version: { type: Number, default: 0 } })
const url = ref('')
const initials = () => props.name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('')

async function load() {
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = ''
  if (!props.hasPhoto || !props.id) return
  try { url.value = URL.createObjectURL(await api.blob(`/api/people/${props.id}/photo?v=${props.version}`)) } catch { /* initials */ }
}
watch(() => [props.id, props.hasPhoto, props.version], load, { immediate: true })
onBeforeUnmount(() => url.value && URL.revokeObjectURL(url.value))
</script>

<template>
  <div class="av" :style="{ width: size + 'px', height: size + 'px', fontSize: size * 0.36 + 'px' }">
    <img v-if="url" :src="url" alt="" />
    <span v-else>{{ initials() }}</span>
  </div>
</template>

<style scoped>
.av { border-radius: 50%; overflow: hidden; flex: none; display: grid; place-items: center; font-weight: 700; color: #99f6e4;
  background: radial-gradient(circle at 30% 30%, #1f6f6a, #0b2f2e); box-shadow: 0 0 0 2px rgba(45,212,191,.35); }
.av img { width: 100%; height: 100%; object-fit: cover; }
</style>
