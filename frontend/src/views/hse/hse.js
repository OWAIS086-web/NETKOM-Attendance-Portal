// Shared bits of the HSE AI pages.
export const ITEMS = [
  ['helmet', 'Helmet', '⛑️'],
  ['safety_jacket', 'Safety jacket', '🦺'],
  ['blue_shirt', 'Blue shirt', '👕'],
  ['safety_shoes', 'Safety shoes', '🥾'],
]
export const when = (s) => (s ? new Date(s).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '—')

// Where each item is on a worker's body (share of the person's box from the top, and a side inset), for the reveals.
export const BANDS = { helmet: [0, 0.2, 0.1], safety_jacket: [0.17, 0.55, 0], blue_shirt: [0.13, 0.3, 0.18], safety_shoes: [0.84, 1, -0.08] }
export function region(box, k) {
  const [t, b, inset] = BANDS[k]
  const w = box[2] - box[0], h = box[3] - box[1]
  return { x: box[0] + w * inset, y: box[1] + h * t, width: w * (1 - 2 * inset), height: h * (b - t) }
}
