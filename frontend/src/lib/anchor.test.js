import { describe, expect, it, vi } from 'vitest'
import { keepInView } from './anchor.js'

function fakeWindow() {
  const listeners = {}
  let callback = null
  const win = {
    scrollY: 100,
    document: { body: {} },
    scrollTo: vi.fn(),
    addEventListener: (name, fn) => { listeners[name] = fn },
    removeEventListener: (name) => { delete listeners[name] },
    ResizeObserver: class {
      constructor(fn) { callback = fn }
      observe() {}
      disconnect() { callback = null }
    },
  }
  return { win, listeners, grow: () => callback?.() }
}

describe('keepInView', () => {
  it('scrolls to the element and again when the page above it grows, until the reader scrolls', () => {
    const { win, listeners, grow } = fakeWindow()
    let top = 500
    const el = { getBoundingClientRect: () => ({ top }) }
    keepInView(el, { win })
    expect(win.scrollTo).toHaveBeenLastCalledWith({ top: 584 }) // 500 + 100 - 16
    top = 800 // a card above it loaded its table
    grow()
    expect(win.scrollTo).toHaveBeenLastCalledWith({ top: 884 })
    listeners.wheel() // the reader scrolls: hands off
    grow()
    expect(win.scrollTo).toHaveBeenCalledTimes(2)
    expect(Object.keys(listeners)).toEqual([])
  })

  it('does nothing without the element', () => {
    const { win } = fakeWindow()
    keepInView(null, { win })()
    expect(win.scrollTo).not.toHaveBeenCalled()
  })
})
