import { expect, test } from 'vitest'

import { isNewYearSeason } from './season'

test('new year decorations run from December to 15 January', () => {
  expect(isNewYearSeason(new Date(2026, 11, 1))).toBe(true)
  expect(isNewYearSeason(new Date(2027, 0, 15))).toBe(true)
  expect(isNewYearSeason(new Date(2027, 0, 16))).toBe(false)
  expect(isNewYearSeason(new Date(2026, 10, 30))).toBe(false)
})
