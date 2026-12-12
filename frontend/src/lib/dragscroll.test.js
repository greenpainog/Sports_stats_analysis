import { describe, expect, it } from 'vitest'
import { DRAG_THRESHOLD, dragScroll } from './dragscroll.js'

/** A scrolling row without a browser: an EventTarget with scrollLeft and pointer capture. */
function fakeRow() {
  const el = new EventTarget()
  el.scrollLeft = 300
  el.captured = null
  el.setPointerCapture = (id) => { el.captured = id }
  el.hasPointerCapture = (id) => el.captured === id
  el.releasePointerCapture = () => { el.captured = null }
  return el
}
function pointer(el, type, clientX, extra = {}) {
  const e = new Event(type, { cancelable: true })
  Object.assign(e, { clientX, pointerType: 'mouse', button: 0, pointerId: 1, ...extra })
  el.dispatchEvent(e)
  return e
}
function click(el) {
  const e = new Event('click', { cancelable: true })
  el.dispatchEvent(e)
  return e
}

describe('dragging the games strip', () => {
  it('scrolls with the mouse and swallows the click on release', () => {
    const el = fakeRow()
    const states = []
    dragScroll(el, (on) => states.push(on))
    pointer(el, 'pointerdown', 500)
    pointer(el, 'pointermove', 420) // 80 px to the left: the row moves on by 80
    expect(el.scrollLeft).toBe(380)
    pointer(el, 'pointermove', 600)
    expect(el.scrollLeft).toBe(200)
    pointer(el, 'pointerup', 600)
    expect(click(el).defaultPrevented).toBe(true) // no card opens
    expect(click(el).defaultPrevented).toBe(false) // the next click is a click again
    expect(states).toEqual([true, false])
    expect(el.captured).toBeNull()
  })

  it('leaves small moves and touch alone, so cards still open', () => {
    const el = fakeRow()
    dragScroll(el)
    pointer(el, 'pointerdown', 500)
    pointer(el, 'pointermove', 500 + DRAG_THRESHOLD - 1)
    pointer(el, 'pointerup', 500 + DRAG_THRESHOLD - 1)
    expect(el.scrollLeft).toBe(300)
    expect(click(el).defaultPrevented).toBe(false)

    pointer(el, 'pointerdown', 500, { pointerType: 'touch' })
    pointer(el, 'pointermove', 300, { pointerType: 'touch' })
    expect(el.scrollLeft).toBe(300) // the browser scrolls touch itself
  })

  it('can be removed', () => {
    const el = fakeRow()
    const stop = dragScroll(el)
    stop()
    pointer(el, 'pointerdown', 500)
    pointer(el, 'pointermove', 300)
    expect(el.scrollLeft).toBe(300)
  })
})
