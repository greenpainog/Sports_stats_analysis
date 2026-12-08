// Team logos and player photos: the API gives their addresses on the leagues' own
// servers, and the browser loads them from there. They are for local use only and come
// out before any public release, so they show only when frontend/.env.local has
// VITE_SHOW_IMAGES=1 (then restart `npm run dev`). Without it, initials as before.

/** True for '1', 'true', 'yes' or 'on' (any case). */
export function imagesOn(value) {
  return ['1', 'true', 'yes', 'on'].includes(String(value ?? '').trim().toLowerCase())
}

export const SHOW_IMAGES = imagesOn(import.meta.env.VITE_SHOW_IMAGES)

/** The picture to show for a team or player ({ name, image }), or null: switch off, none known, or not https. */
export function imageOf(entity, on = SHOW_IMAGES) {
  const address = entity?.image
  return on && typeof address === 'string' && address.startsWith('https://') ? address : null
}
