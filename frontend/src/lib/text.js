// The agent answers in text with **bold** markers and, now and then, a Markdown table.
// Escape everything first, then turn only **...** into <b>...</b> and |-tables into <table>,
// so nothing in the answer can inject HTML.
const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

export const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ESCAPES[c])

const bold = (html) => html.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
const isRow = (line) => /^\s*\|.*\|\s*$/.test(line)
const isRule = (line) => /^\s*\|(\s*:?-{2,}:?\s*\|)+\s*$/.test(line)
const cells = (line) => line.trim().slice(1, -1).split('|').map((c) => bold(escapeHtml(c.trim())))

/** Consecutive |-lines as one table: the first is the header when a |---| line follows it. */
function table(lines) {
  const hasHead = lines.length > 1 && isRule(lines[1])
  const head = hasHead ? `<thead><tr>${cells(lines[0]).map((c) => `<th>${c}</th>`).join('')}</tr></thead>` : ''
  const body = lines.slice(hasHead ? 2 : 0).filter((l) => !isRule(l))
    .map((l) => `<tr>${cells(l).map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')
  // No newlines inside: the answer box keeps line breaks (white-space: pre-line).
  return `<div class="md-table"><table>${head}<tbody>${body}</tbody></table></div>`
}

export function agentHtml(text) {
  const out = []
  const lines = String(text).split('\n')
  for (let i = 0; i < lines.length; i += 1) {
    if (!isRow(lines[i])) {
      out.push(bold(escapeHtml(lines[i])))
      continue
    }
    const rows = []
    while (i < lines.length && isRow(lines[i])) rows.push(lines[i++])
    i -= 1
    out.push(table(rows))
  }
  return out.join('\n')
}
