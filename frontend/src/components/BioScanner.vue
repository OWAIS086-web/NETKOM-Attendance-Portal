<script setup>
// "Biometric verification" HUD shown over the image while the AI processes it.
import FaceHologram from './FaceHologram.vue'
defineProps({ stage: { type: String, default: 'Scanning…' }, done: { type: Boolean, default: false } })
const ticks = Array.from({ length: 60 }, (_, i) => i * 6)
</script>

<template>
  <div class="scanner" :class="{ done }">
    <div class="title"><small>AI ATTENDANCE</small><b>Biometric Verification</b></div>

    <div class="ring-box">
      <svg class="rings" viewBox="0 0 300 300">
        <g class="spin-slow">
          <line v-for="a in ticks" :key="a" x1="150" y1="8" x2="150" :y2="a % 30 === 0 ? 22 : 15"
                :transform="`rotate(${a} 150 150)`" stroke="#2dd4bf" :stroke-width="a % 30 === 0 ? 2 : 1" opacity=".7" />
        </g>
        <circle class="spin-fast" cx="150" cy="150" r="126" fill="none" stroke="#5eead4" stroke-width="3"
                stroke-dasharray="140 60 30 60" stroke-linecap="round" />
        <circle class="spin-rev" cx="150" cy="150" r="112" fill="none" stroke="#14b8a6" stroke-width="1.5" stroke-dasharray="4 8" />
        <circle cx="150" cy="150" r="100" fill="rgba(4,47,46,.55)" stroke="#2dd4bf" stroke-width="1" opacity=".9" />
        <path class="sweep" d="M150 150 L150 24 A126 126 0 0 1 259 87 Z" fill="url(#sw)" />
        <defs>
          <linearGradient id="sw" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#5eead4" stop-opacity=".45" /><stop offset="100%" stop-color="#5eead4" stop-opacity="0" />
          </linearGradient>
        </defs>
      </svg>
      <div class="face"><FaceHologram :size="120" :scanning="!done" /></div>
      <svg v-if="done" class="check" viewBox="0 0 60 60"><circle cx="30" cy="30" r="26" /><path d="M18 31 L27 40 L43 22" /></svg>
    </div>

    <div class="status"><span class="dot" /> {{ stage }}</div>
    <div class="secure">🔒 100% secure on-premise verification</div>
  </div>
</template>

<style scoped>
.scanner { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px;
  background: radial-gradient(circle at center, rgba(4,30,30,.55), rgba(2,10,12,.85)); backdrop-filter: blur(2px); color: #ccfbf1; }
.title { text-align: center; display: flex; flex-direction: column; gap: 2px; }
.title small { color: #5eaaa3; letter-spacing: 2px; font-size: 11px; }
.title b { font-size: 18px; }
.ring-box { position: relative; width: min(300px, 70%); aspect-ratio: 1; }
.rings { width: 100%; height: 100%; filter: drop-shadow(0 0 10px rgba(45,212,191,.6)); }
.spin-slow, .spin-fast, .spin-rev, .sweep { transform-origin: 150px 150px; }
.spin-slow { animation: spin 18s linear infinite; }
.spin-fast { animation: spin 2.6s linear infinite; }
.spin-rev { animation: spin 7s linear infinite reverse; }
.sweep { animation: spin 3s linear infinite; }
.face { position: absolute; inset: 0; display: grid; place-items: center; }
.check { position: absolute; left: 50%; top: 50%; width: 64px; transform: translate(-50%, -50%); animation: pop .4s ease-out both; }
.check circle { fill: rgba(4,47,46,.85); stroke: #5eead4; stroke-width: 3; }
.check path { fill: none; stroke: #5eead4; stroke-width: 5; stroke-linecap: round; stroke-linejoin: round; stroke-dasharray: 40; animation: draw .5s .2s ease-out both; }
.done .spin-fast, .done .sweep { animation-duration: 8s; opacity: .5; }
.status { background: rgba(4,47,46,.9); border: 1px solid #2dd4bf; padding: 8px 18px; border-radius: 999px; font-size: 14px; }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #5eead4; margin-right: 6px; animation: blink 1s infinite; }
.secure { font-size: 12px; color: #5eaaa3; }
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes blink { 50% { opacity: .2; } }
@keyframes pop { from { transform: translate(-50%, -50%) scale(.3); opacity: 0; } }
@keyframes draw { from { stroke-dashoffset: 40; } to { stroke-dashoffset: 0; } }
</style>
