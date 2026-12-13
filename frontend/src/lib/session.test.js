import { beforeEach, describe, expect, it, vi } from 'vitest'

const answers = []
vi.stubGlobal('fetch', vi.fn(async () => {
  const [status, body] = answers.shift()
  return { status, ok: status === 200, json: async () => body }
}))

const { canImport, loadSession, oddsHere, session, signInWith } = await import('./session.js')

describe('session', () => {
  beforeEach(() => { answers.length = 0 })

  it('on a PC without a key: everything, odds included', async () => {
    answers.push([200, { public: false, signed_in: true }])
    await loadSession()
    expect(canImport.value).toBe(true)
    expect(oddsHere.value).toBe(true)
  })

  it('on the public site: no imports until signed in, never odds', async () => {
    answers.push([200, { public: true, signed_in: false }])
    await loadSession()
    expect(canImport.value).toBe(false)
    expect(oddsHere.value).toBe(false)
    answers.push([401, { detail: "That's not the key." }])
    expect(await signInWith('wrong')).toBe("That's not the key.")
    answers.push([200, { public: true, signed_in: true }])
    expect(await signInWith('right')).toBeNull()
    expect(session.signedIn).toBe(true)
    expect(canImport.value).toBe(true)
    expect(oddsHere.value).toBe(false)
  })
})
