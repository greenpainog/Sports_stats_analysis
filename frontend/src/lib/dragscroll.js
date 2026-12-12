// Drag a sideways-scrolling row with the mouse: hold anywhere on it and move left or right.
// Touch and pens already scroll natively, so only the mouse is handled. A press only becomes
// a drag after it moves a few pixels, so plain clicks on the cards (links) still work; after a
// drag, the click that the browser fires on release is swallowed so no card opens.

export const DRAG_THRESHOLD = 5 // pixels before a press counts as a drag

/**
 * Make `el` drag-scrollable. onDragging(true/false) is told when a drag starts and ends (for
 * the grabbing cursor). Returns a function that removes the listeners.
 */
export function dragScroll(el, onDragging = () => {}) {
  let pressed = false
  let moved = false
  let startX = 0
  let startScroll = 0
  let pointerId = null

  function down(e) {
    if (e.pointerType !== 'mouse' || e.button !== 0) return
    pressed = true
    moved = false
    startX = e.clientX
    startScroll = el.scrollLeft
    pointerId = e.pointerId
  }
  function move(e) {
    if (!pressed) return
    const dx = e.clientX - startX
    if (!moved) {
      if (Math.abs(dx) < DRAG_THRESHOLD) return
      moved = true
      el.setPointerCapture?.(pointerId)
      onDragging(true)
    }
    el.scrollLeft = startScroll - dx
  }
  function up() {
    if (!pressed) return
    pressed = false
    if (el.hasPointerCapture?.(pointerId)) el.releasePointerCapture(pointerId)
    if (moved) onDragging(false)
  }
  function click(e) {
    if (!moved) return
    moved = false
    e.preventDefault()
    e.stopPropagation()
  }
  // Links and pictures would start the browser's own drag-and-drop instead.
  function nativeDrag(e) {
    e.preventDefault()
  }

  el.addEventListener('pointerdown', down)
  el.addEventListener('pointermove', move)
  el.addEventListener('pointerup', up)
  el.addEventListener('pointercancel', up)
  el.addEventListener('click', click, true)
  el.addEventListener('dragstart', nativeDrag)
  return () => {
    el.removeEventListener('pointerdown', down)
    el.removeEventListener('pointermove', move)
    el.removeEventListener('pointerup', up)
    el.removeEventListener('pointercancel', up)
    el.removeEventListener('click', click, true)
    el.removeEventListener('dragstart', nativeDrag)
  }
}
