<script setup>
// Animated wireframe "AI face" used on the login page and the biometric scanner.
defineProps({ size: { type: Number, default: 220 }, scanning: { type: Boolean, default: true } })

// Head outline (front view), 200 x 240 box.
const HEAD = 'M100 10 C150 10 170 50 170 95 C170 120 166 135 160 150 C152 185 130 215 100 228 C70 215 48 185 40 150 C34 135 30 120 30 95 C30 50 50 10 100 10 Z'
const rows = Array.from({ length: 15 }, (_, i) => 22 + i * 14)
const cols = Array.from({ length: 11 }, (_, i) => 35 + i * 13)
const nodes = []
rows.forEach((y, r) => cols.forEach((x, c) => { if ((r + c) % 3 === 0) nodes.push({ x, y, d: ((r * 7 + c * 3) % 10) / 5 }) }))
</script>

<template>
  <svg class="holo" :class="{ scanning }" :width="size" :height="size * 1.2" viewBox="0 0 200 240">
    <defs>
      <clipPath id="headClip"><path :d="HEAD" /></clipPath>
      <radialGradient id="headFill" cx="50%" cy="40%" r="60%">
        <stop offset="0%" stop-color="#2dd4bf" stop-opacity=".35" />
        <stop offset="100%" stop-color="#0f766e" stop-opacity="0" />
      </radialGradient>
      <linearGradient id="beam" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#5eead4" stop-opacity="0" />
        <stop offset="100%" stop-color="#5eead4" stop-opacity=".8" />
      </linearGradient>
      <filter id="glow"><feGaussianBlur stdDeviation="2.2" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
    </defs>

    <path :d="HEAD" fill="url(#headFill)" />
    <g clip-path="url(#headClip)" stroke="#2dd4bf" stroke-width=".6" opacity=".55">
      <path v-for="y in rows" :key="'r' + y" :d="`M20 ${y} Q100 ${y + 8} 180 ${y}`" fill="none" />
      <path v-for="x in cols" :key="'c' + x" :d="`M${x} 0 Q${100 + (x - 100) * 1.15} 120 ${x} 240`" fill="none" />
      <circle v-for="(n, i) in nodes" :key="i" :cx="n.x" :cy="n.y" r="1.4" fill="#99f6e4" stroke="none"
              class="node" :style="{ animationDelay: n.d + 's' }" />
      <rect v-if="scanning" class="beam" x="0" y="-40" width="200" height="40" fill="url(#beam)" stroke="none" />
    </g>

    <g filter="url(#glow)" fill="none" stroke="#5eead4">
      <path :d="HEAD" stroke-width="1.8" />
      <!-- eyes, brows, nose, mouth -->
      <path d="M60 92 Q72 84 84 92 Q72 98 60 92 Z M116 92 Q128 84 140 92 Q128 98 116 92 Z" stroke-width="1.4" />
      <circle cx="72" cy="92" r="3" fill="#ccfbf1" class="eye" /><circle cx="128" cy="92" r="3" fill="#ccfbf1" class="eye" />
      <path d="M56 78 Q70 70 86 76 M114 76 Q130 70 144 78" stroke-width="1.2" />
      <path d="M100 98 L94 140 Q100 146 106 140" stroke-width="1.2" />
      <path d="M78 172 Q100 184 122 172 M84 172 Q100 168 116 172" stroke-width="1.3" />
    </g>
  </svg>
</template>

<style scoped>
.holo { filter: drop-shadow(0 0 18px rgba(45, 212, 191, .55)); animation: float 4s ease-in-out infinite; }
.node { animation: twinkle 2s ease-in-out infinite; }
.eye { animation: twinkle 3s ease-in-out infinite; }
.beam { animation: beam 2.4s linear infinite; }
@keyframes beam { from { transform: translateY(0); } to { transform: translateY(290px); } }
@keyframes twinkle { 50% { opacity: .15; } }
@keyframes float { 50% { transform: translateY(-6px); } }
</style>
