<script setup>
// A site photo with a numbered box around every worker (green: all gear, red: something missing).
import { onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../../api'

const props = defineProps({ photo: Object, selected: Number })
const emit = defineEmits(['pick'])
const url = ref('')
async function load() {
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = ''
  try { url.value = URL.createObjectURL(await api.blob(`/api/hse/photos/${props.photo.id}/image`)) } catch { /* shown empty */ }
}
watch(() => props.photo.id, load, { immediate: true })
onBeforeUnmount(() => url.value && URL.revokeObjectURL(url.value))
const pct = (p, b) => {
  const W = props.photo.width || 1, H = props.photo.height || 1
  return { left: `${(b[0] / W) * 100}%`, top: `${(b[1] / H) * 100}%`, width: `${((b[2] - b[0]) / W) * 100}%`, height: `${((b[3] - b[1]) / H) * 100}%` }
}
</script>

<template>
  <div class="hp">
    <img v-if="url" :src="url" alt="site photo" />
    <div v-else class="hp-empty muted">Loading…</div>
    <template v-if="url && photo.width">
      <button v-for="(p, i) in photo.people || []" :key="p.id" class="hp-box"
              :class="[p.compliant ? 'good' : 'bad', { sel: selected === p.id }]" :style="pct(p, p.box)"
              :title="p.name || 'Unknown'" @click.stop="emit('pick', p.id)">
        <span>{{ i + 1 }}</span>
      </button>
    </template>
  </div>
</template>

<style scoped>
.hp { position: relative; width: 100%; border-radius: 12px; overflow: hidden; background: #031012; }
.hp img { display: block; width: 100%; height: auto; }
.hp-empty { aspect-ratio: 4/3; display: grid; place-items: center; }
.hp-box { position: absolute; padding: 0; background: transparent; border: 2px solid; border-radius: 6px; cursor: pointer; }
.hp-box span { position: absolute; left: -2px; top: -2px; font-size: 12px; font-weight: 700; padding: 1px 6px; border-radius: 6px 0 6px 0; color: #fff; }
.hp-box.good { border-color: #22c55e; } .hp-box.good span { background: #16a34a; }
.hp-box.bad { border-color: #f43f5e; } .hp-box.bad span { background: #e11d48; }
.hp-box.sel { box-shadow: 0 0 0 3px #fbbf24; border-color: #fbbf24; }
</style>
