import { describe, expect, it } from 'vitest'
import { imageOf, imagesOn } from './images.js'

describe('pictures', () => {
  it('reads the switch', () => {
    expect(['1', 'true', 'ON', ' yes '].map(imagesOn)).toEqual([true, true, true, true])
    expect(['', '0', 'false', 'off', undefined, null].map(imagesOn)).toEqual([false, false, false, false, false, false])
  })

  it('shows a picture only when switched on and known', () => {
    const team = { name: 'Alpha', image: 'https://cdn.example/alpha.png' }
    expect(imageOf(team, true)).toBe('https://cdn.example/alpha.png')
    expect(imageOf(team, false)).toBeNull()
    expect(imageOf({ name: 'Beta', image: null }, true)).toBeNull()
    expect(imageOf({ name: 'Beta' }, true)).toBeNull()
    expect(imageOf({ name: 'Gamma', image: 'http://cdn.example/g.png' }, true)).toBeNull()
    expect(imageOf(null, true)).toBeNull()
  })
})
