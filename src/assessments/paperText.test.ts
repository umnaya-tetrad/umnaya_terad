import { describe, expect, it } from 'vitest'
import { completeMath, paperParts, paperValue } from './paperText'

describe('printable worksheet text', () => {
  it('keeps the original print delimiters and whitespace through an edit', () => {
    const original = 'Найдите $x$ из уравнения.\n\\[\\frac{x}{2}=7\\]'
    const parts = paperParts(original)
    expect(parts.map(part => part.kind)).toEqual(['text', 'math', 'text', 'math', 'text'])
    expect(paperValue(parts)).toBe(original)
    parts[3].value = '\\frac{x}{3}=7'
    expect(paperValue(parts)).toBe('Найдите $x$ из уравнения.\n\\[\\frac{x}{3}=7\\]')
  })

  it('distinguishes a formula with empty slots from a complete fraction', () => {
    expect(completeMath('\\frac{3}{5}')).toBe(true)
    expect(completeMath('\\frac{3}{\\placeholder{}}')).toBe(false)
    expect(completeMath('\\sqrt{}')).toBe(false)
    expect(completeMath('')).toBe(false)
  })
})
