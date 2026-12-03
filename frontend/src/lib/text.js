// The agent answers in text with **bold** markers. Escape everything, then turn only
// **...** into <b>...</b>, so nothing in the answer can inject HTML.
const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ESCAPES[c])

export function agentHtml(text) {
  return escapeHtml(text).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
}
