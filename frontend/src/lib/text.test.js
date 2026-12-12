import { describe, expect, it } from 'vitest'
import { agentHtml } from './text.js'

describe("the agent's text", () => {
  it('escapes HTML and keeps only bold', () => {
    expect(agentHtml('**Aris** <script>x</script> & co')).toBe('<b>Aris</b> &lt;script&gt;x&lt;/script&gt; &amp; co')
  })

  it('turns a Markdown table into a table', () => {
    const text = 'Per game:\n\n| Stat | Kolossos | Aris |\n|---|---:|---:|\n| Points | 75.2 (#8) | **80.2** |\n| <b>FT</b> | 11.2 | 19.0 |\n\nAris scored more.'
    expect(agentHtml(text)).toBe('Per game:\n\n<div class="md-table"><table><thead><tr><th>Stat</th><th>Kolossos</th>'
      + '<th>Aris</th></tr></thead><tbody><tr><td>Points</td><td>75.2 (#8)</td><td><b>80.2</b></td></tr>'
      + '<tr><td>&lt;b&gt;FT&lt;/b&gt;</td><td>11.2</td><td>19.0</td></tr></tbody></table></div>\n\nAris scored more.')
  })

  it('leaves a lone | in a sentence alone', () => {
    expect(agentHtml('a | b')).toBe('a | b')
  })
})
