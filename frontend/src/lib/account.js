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

/** What the account menu says under the email. */
export function accountNote(account) {
  if (!account) return ''
  return account.role === 'admin' ? 'Admin: unlimited search' : 'Search comes with plans, soon'
}
