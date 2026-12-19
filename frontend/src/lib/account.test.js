import { describe, expect, it, vi } from 'vitest'

const answers = []
vi.stubGlobal('fetch', vi.fn(async (url, options) => {
  answers.calls.push([url, options])
  const [status, body] = answers.shift()
  return { status, ok: status === 200, json: async () => body }
}))
answers.calls = []

const { accountNote, checkAccountForm, closeAccount, openAccount, planText, popup, renewDay } = await import('./account.js')
const { accountWith, session } = await import('./session.js')

describe('the account form', () => {
  it('checks the email, the password length and the confirmation before sending', () => {
    const good = { email: 'fan@example.com', password: 'long enough!', confirm: 'long enough!' }
    expect(checkAccountForm('sign-up', good)).toBeNull()
    expect(checkAccountForm('sign-up', { ...good, email: 'fan' })).toMatch(/email/)
    expect(checkAccountForm('sign-up', { ...good, password: 'short', confirm: 'short' })).toMatch(/at least 10/)
    expect(checkAccountForm('sign-up', { ...good, confirm: 'different!!' })).toMatch(/match/)
    expect(checkAccountForm('sign-in', { email: 'fan@example.com', password: 'x' })).toBeNull()  // the API judges
    expect(checkAccountForm('sign-in', { email: 'fan@example.com', password: '' })).toMatch(/password/)
  })

  it('opens and closes the pop-up, remembering what to do after', () => {
    const after = () => {}
    openAccount('sign-up', after)
    expect(popup.mode).toBe('sign-up')
    expect(popup.after).toBe(after)
    closeAccount()
    expect(popup.mode).toBeNull()
  })

  it('says what each role may do, and a plan\'s tokens left', () => {
    expect(accountNote({ role: 'admin', plan: null })).toMatch(/unlimited/)
    const plan = { period: 'week', tokens: 50000, used: 37700, left: 12300, resets_at: '2026-12-21T00:00:00+00:00' }
    expect(planText(plan)).toBe('12,300 of 50,000 tokens left this week')
    expect(accountNote({ role: 'user', plan })).toBe('12,300 of 50,000 tokens left this week · renews Mon 21 Dec')
    expect(renewDay('2027-01-01T00:00:00+00:00')).toBe('Fri 1 Jan')
    expect(accountNote(null)).toBe('')
  })
})

describe('signing in to an account', () => {
  it('sends the email and password, then shows the account', async () => {
    answers.push([401, { detail: 'Wrong email or password.' }])
    expect(await accountWith('sign-in', 'fan@example.com', 'wrong one')).toBe('Wrong email or password.')
    expect(answers.calls.at(-1)[0]).toBe('/api/account/sign-in')

    answers.push([200, { public: true, signed_in: true, accounts: true,
      account: { email: 'owner@example.com', role: 'admin' } }])
    expect(await accountWith('sign-in', 'owner@example.com', 'right password')).toBeNull()
    expect(session.account).toEqual({ email: 'owner@example.com', role: 'admin' })
    expect(session.signedIn).toBe(true)
  })

  it('turns a validation answer into a plain message', async () => {
    answers.push([422, { detail: [{ msg: 'too long' }] }])
    expect(await accountWith('sign-up', 'fan@example.com', 'x'.repeat(200))).toBe('Check the email and the password.')
  })
})
