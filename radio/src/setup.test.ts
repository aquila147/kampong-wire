/**
 * Smoke test: verifies the test environment and fast-check are working.
 * Real tests live in src/services/, src/hooks/, and src/components/.
 */
import { describe, it, expect } from 'vitest'
import * as fc from 'fast-check'

describe('test environment', () => {
  it('vitest is running', () => {
    expect(1 + 1).toBe(2)
  })

  it('fast-check is available', () => {
    fc.assert(
      fc.property(fc.integer(), fc.integer(), (a, b) => {
        return a + b === b + a
      }),
    )
  })
})
