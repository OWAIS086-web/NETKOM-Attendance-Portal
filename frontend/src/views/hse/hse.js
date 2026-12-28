// Shared bits of the HSE AI pages.
export const ITEMS = [
  ['helmet', 'Helmet', '⛑️'],
  ['safety_jacket', 'Safety jacket', '🦺'],
  ['blue_shirt', 'Blue shirt', '👕'],
  ['safety_shoes', 'Safety shoes', '🥾'],
]
export const when = (s) => (s ? new Date(s).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '—')
