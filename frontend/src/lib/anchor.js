// Scrolling to a card further down a page whose cards above it are still loading their data.

const READER = ['wheel', 'touchstart', 'keydown', 'mousedown']

/**
 * Bring `el` to the top of the window and keep it there while the page above it grows (cards loading
 * their tables), until the reader scrolls or clicks, or `ms` pass. Returns a function that stops it.
 */
export function keepInView(el, { ms = 3000, offset = 16, win = window } = {}) {
  if (!el) return () => {}
  const place = () => win.scrollTo({ top: el.getBoundingClientRect().top + win.scrollY - offset })
  const Observer = win.ResizeObserver
  const observer = Observer ? new Observer(place) : null
  let timer = null
  const stop = () => {
    observer?.disconnect()
    clearTimeout(timer)
    for (const name of READER) win.removeEventListener(name, stop)
  }
  observer?.observe(win.document.body)
  for (const name of READER) win.addEventListener(name, stop, { passive: true })
  timer = setTimeout(stop, ms)
  place()
  return stop
}
