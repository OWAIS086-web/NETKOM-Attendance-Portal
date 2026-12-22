<script setup>
// Shown by ask() from ../dialog.js, mounted once in App.vue.
import { watch, nextTick, ref, onMounted, onBeforeUnmount } from 'vue'
import { dialog, answer } from '../dialog'

const okBtn = ref(null)
watch(() => dialog.open, async (open) => { if (open) { await nextTick(); okBtn.value?.focus() } })
function onKey(e) {
  if (!dialog.open) return
  if (e.key === 'Escape') { e.preventDefault(); answer(false) }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <transition name="dlg">
      <div v-if="dialog.open" class="dlg-scrim" @mousedown.self="answer(false)">
        <div class="dlg" :class="{ danger: dialog.opts.danger }" role="alertdialog" aria-modal="true"
          :aria-labelledby="'dlg-title'" :aria-describedby="'dlg-msg'">
          <div class="dlg-icon">
            <svg v-if="dialog.opts.danger" viewBox="0 0 24 24"><path d="M9 3h6l1 1h4v2H4V4h4l1-1Zm-3 5h12l-1 13H7L6 8Zm4 2v9h1.5v-9H10Zm3.5 0v9H15v-9h-1.5Z" /></svg>
            <svg v-else viewBox="0 0 24 24"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 15h-2v-2h2v2Zm0-4h-2V7h2v6Z" /></svg>
          </div>
          <div class="dlg-body">
            <h3 id="dlg-title">{{ dialog.opts.title }}</h3>
            <p v-if="dialog.opts.message" id="dlg-msg">{{ dialog.opts.message }}</p>
            <ul v-if="dialog.opts.details?.length">
              <li v-for="(d, i) in dialog.opts.details" :key="i">{{ d }}</li>
            </ul>
            <p v-if="dialog.opts.danger && dialog.opts.undo !== true" class="dlg-warn">This cannot be undone.</p>
          </div>
          <div class="dlg-actions">
            <button class="ghost" type="button" @click="answer(false)">{{ dialog.opts.cancel }}</button>
            <button v-if="dialog.opts.alt" class="ghost alt" :class="{ bad: dialog.opts.altDanger }" type="button" @click="answer('alt')">{{ dialog.opts.alt }}</button>
            <button ref="okBtn" type="button" :class="dialog.opts.danger ? 'dlg-danger' : ''" @click="answer(true)">{{ dialog.opts.ok }}</button>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<style>
.dlg-scrim { position: fixed; inset: 0; z-index: 1000; display: grid; place-items: center; padding: 16px;
  background: rgba(2, 10, 11, .72); backdrop-filter: blur(4px); }
.dlg { width: min(460px, 100%); display: grid; grid-template-columns: auto 1fr; gap: 14px 16px; padding: 22px;
  border-radius: 18px; border: 1px solid var(--line); color: var(--text);
  background: linear-gradient(180deg, #0f2a2c, #0a1f21); box-shadow: 0 24px 60px rgba(0,0,0,.55), 0 0 0 1px rgba(45,212,191,.06) inset; }
.dlg-icon { width: 44px; height: 44px; border-radius: 12px; display: grid; place-items: center; background: rgba(45,212,191,.12); color: var(--acc); }
.dlg.danger .dlg-icon { background: rgba(244,63,94,.12); color: var(--bad); }
.dlg-icon svg { width: 24px; height: 24px; fill: currentColor; }
.dlg-body h3 { margin: 2px 0 6px; font-size: 17px; }
.dlg-body p { margin: 0 0 6px; color: #b6d8d4; font-size: 14px; line-height: 1.5; white-space: pre-line; }
.dlg-body ul { margin: 4px 0 6px; padding-left: 18px; color: var(--muted); font-size: 13px; line-height: 1.55; }
.dlg-body .dlg-warn { color: #fda4af; font-size: 12.5px; margin-top: 4px; }
.dlg-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.dlg-actions button { min-width: 92px; }
.dlg-actions .alt.bad { color: var(--bad); border-color: rgba(244,63,94,.5); }
button.dlg-danger { background: linear-gradient(180deg, #fb7185, #e11d48); color: #fff; border: 0; }
button.dlg-danger:hover { filter: brightness(1.08); }
.dlg-enter-active, .dlg-leave-active { transition: opacity .16s ease; }
.dlg-enter-active .dlg, .dlg-leave-active .dlg { transition: transform .18s ease; }
.dlg-enter-from, .dlg-leave-to { opacity: 0; }
.dlg-enter-from .dlg, .dlg-leave-to .dlg { transform: translateY(8px) scale(.97); }
@media (max-width: 480px) { .dlg { grid-template-columns: 1fr; } .dlg-actions button { flex: 1; } }
</style>
