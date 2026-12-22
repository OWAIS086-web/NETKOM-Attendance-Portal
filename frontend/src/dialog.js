// The portal's own confirm dialog (instead of the browser's plain confirm()). Usage:
//   if (!(await ask({ title: 'Delete chat?', message: '...', ok: 'Delete', danger: true }))) return
// With `alt`, a third button: the promise gives 'alt' when it is chosen. Cancel / Esc / click outside = false.
import { reactive } from 'vue'

export const dialog = reactive({ open: false, opts: {}, resolve: null })

export function ask(opts) {
  if (dialog.resolve) dialog.resolve(false)          // a new question replaces an open one
  return new Promise((resolve) => {
    Object.assign(dialog, { open: true, opts: { cancel: 'Cancel', ok: 'OK', ...opts }, resolve })
  })
}

export function answer(value) {
  const r = dialog.resolve
  Object.assign(dialog, { open: false, resolve: null })
  if (r) r(value)
}
