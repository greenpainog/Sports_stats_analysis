// The Sign in / Sign up pop-up (components/AccountPopup.vue): which form is open, what to do once
// signed in, and the checks run before anything is sent (the API checks the same again).
import { reactive } from 'vue'

export const MIN_PASSWORD = 10
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export const popup = reactive({ mode: null, after: null })

/** Open the pop-up on 'sign-in' or 'sign-up'; `after` runs once the browser is signed in. */
export function openAccount(mode = 'sign-in', after = null) {
  popup.mode = mode
  popup.after = after
}

export function closeAccount() {
  popup.mode = null
  popup.after = null
}

/** A message for what's wrong with the form, or null when it can be sent. */
export function checkAccountForm(mode, { email = '', password = '', confirm = '' }) {
  if (!EMAIL.test(email.trim())) return "That doesn't look like an email address."
  if (mode === 'sign-in') return password ? null : 'Type your password.'
  if (password.length < MIN_PASSWORD) return `The password needs at least ${MIN_PASSWORD} characters.`
  if (password !== confirm) return "The two passwords don't match."
  return null
}

const NUMBER = new Intl.NumberFormat('en-GB')

/** The day a plan renews, e.g. "Mon 21 Dec" (periods start at midnight UTC). */
export function renewDay(iso) {
  return new Date(iso).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' })
    .replace(',', '')
}

/** "12,300 of 50,000 tokens left this week" for a plan ({ period, tokens, left, resets_at }). */
export function planText(plan) {
  if (!plan) return ''
  return `${NUMBER.format(plan.left)} of ${NUMBER.format(plan.tokens)} tokens left this ${plan.period}`
}

/** What the account menu says under the email. */
export function accountNote(account) {
  if (!account) return ''
  if (account.role === 'admin' || !account.plan) return 'Admin: unlimited search'
  return `${planText(account.plan)} · renews ${renewDay(account.plan.resets_at)}`
}
