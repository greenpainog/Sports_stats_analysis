// Days for the Scores page. A day is a 'YYYY-MM-DD' key in the browser's own time zone,
// so a game at 20:45 UTC on the 5th shows on the 5th or the 6th depending on where you are.

const pad = (n) => String(n).padStart(2, '0')

/** The local day of a Date: '2026-12-05'. */
export const dayKey = (date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`

/** Local midnight of a day key. */
export function fromDayKey(key) {
  const [y, m, d] = key.split('-').map(Number)
  return new Date(y, m - 1, d)
}

export const isDayKey = (key) => typeof key === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(key) && dayKey(fromDayKey(key)) === key

export function addDays(key, n) {
  const date = fromDayKey(key)
  date.setDate(date.getDate() + n)
  return dayKey(date)
}

/** 'YYYY-MM' of a day key. */
export const monthKey = (key) => key.slice(0, 7)

export function addMonths(month, n) {
  const [y, m] = month.split('-').map(Number)
  const date = new Date(y, m - 1 + n, 1)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}`
}

/** The month's games range for GET /games: local midnight of the 1st to the next 1st, in UTC. */
export function monthRange(month) {
  const start = fromDayKey(`${month}-01`)
  const end = fromDayKey(`${addMonths(month, 1)}-01`)
  return { start: start.toISOString(), end: end.toISOString() }
}

/**
 * The calendar grid of a month: whole weeks from Sunday to Saturday, as
 * [{ key, day, inMonth }], with the days of the months around it greyed out.
 */
export function monthGrid(month) {
  const first = fromDayKey(`${month}-01`)
  let key = addDays(`${month}-01`, -first.getDay())
  const days = []
  do {
    for (let i = 0; i < 7; i++) {
      days.push({ key, day: fromDayKey(key).getDate(), inMonth: monthKey(key) === month })
      key = addDays(key, 1)
    }
  } while (monthKey(key) === month)
  return days
}

/** Games grouped by their local day: { '2026-12-05': [game, ...] }, each day in start order. */
export function groupByDay(games) {
  const days = {}
  for (const game of games) (days[dayKey(new Date(game.start_time))] ??= []).push(game)
  for (const list of Object.values(days)) list.sort((a, b) => a.start_time.localeCompare(b.start_time))
  return days
}

/** The nearest day before (direction -1) or after (+1) `key` among `days`, or null. */
export function nearestDay(days, key, direction) {
  const sorted = [...days].sort()
  if (direction > 0) return sorted.find((d) => d > key) ?? null
  return sorted.reverse().find((d) => d < key) ?? null
}

const LONG_DAY = new Intl.DateTimeFormat('en-US', { weekday: 'long', month: 'long', day: 'numeric' })
const SHORT_DAY = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric' })
const MONTH = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

/** 'Today', 'Yesterday', 'Tomorrow', or 'Saturday, December 5' (with the year when it isn't this year's). */
export function dayLabel(key, today) {
  const near = { [-1]: 'Yesterday', 0: 'Today', 1: 'Tomorrow' }
  for (const [offset, word] of Object.entries(near)) if (addDays(today, Number(offset)) === key) return word
  const label = LONG_DAY.format(fromDayKey(key))
  return key.slice(0, 4) === today.slice(0, 4) ? label : `${label}, ${key.slice(0, 4)}`
}

export const shortDayLabel = (key) => SHORT_DAY.format(fromDayKey(key))
export const monthLabel = (month) => MONTH.format(fromDayKey(`${month}-01`))
export const timeLabel = (iso) => TIME.format(new Date(iso))
