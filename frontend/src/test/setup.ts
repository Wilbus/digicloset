import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// jsdom implements neither of these, and the upload queue calls both: add()
// takes a blob URL so a triage card renders before any network, and
// clearCompleted() revokes it.
if (!URL.createObjectURL) {
  URL.createObjectURL = vi.fn(() => `blob:mock/${Math.random().toString(16).slice(2)}`)
}
if (!URL.revokeObjectURL) {
  URL.revokeObjectURL = vi.fn()
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})
