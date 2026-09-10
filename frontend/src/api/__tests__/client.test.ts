/**
 * Error unwrapping. The UI shows `ApiError.message` directly, so whatever this
 * produces is what the user reads when something goes wrong.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '../client'

const fetchMock = vi.fn()

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

function reply(status: number, body: unknown, statusText = 'Server Error') {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    json: async () => {
      if (typeof body === 'string') throw new SyntaxError('not json')
      return body
    },
  }
}

describe('request error handling', () => {
  it('joins FastAPI per-field validation details', async () => {
    // 422s arrive as a list of objects, not a string. Rendering that raw shows
    // "[object Object]" where the reason should be.
    fetchMock.mockResolvedValue(
      reply(422, { detail: [{ msg: 'name too long' }, { msg: 'category is required' }] }),
    )

    await expect(api.listItems()).rejects.toThrow('name too long; category is required')
  })

  it('uses a plain string detail as-is', async () => {
    fetchMock.mockResolvedValue(reply(404, { detail: 'item not found' }))

    await expect(api.listItems()).rejects.toThrow('item not found')
  })

  it('falls back to the status text when the body is not JSON', async () => {
    fetchMock.mockResolvedValue(reply(502, 'nope', 'Bad Gateway'))

    await expect(api.listItems()).rejects.toThrow('Bad Gateway')
  })

  it('carries the status code on the error', async () => {
    fetchMock.mockResolvedValue(reply(409, { detail: 'no body points' }))

    await expect(api.listItems()).rejects.toMatchObject({ status: 409 })
    await expect(api.listItems()).rejects.toBeInstanceOf(ApiError)
  })

  it('resolves a 204 without trying to parse a body', async () => {
    // DELETE returns no content; calling .json() on it would throw.
    const json = vi.fn(async () => {
      throw new Error('should not be called')
    })
    fetchMock.mockResolvedValue({ ok: true, status: 204, statusText: 'No Content', json })

    await expect(api.deleteItem('item-1')).resolves.toBeUndefined()
    expect(json).not.toHaveBeenCalled()
  })

  it('sends the session cookie on every request', async () => {
    // Same origin in production, proxied in dev -- either way the cookie has to
    // ride along or every call 401s.
    fetchMock.mockResolvedValue(reply(200, []))
    await api.listItems()

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' })
  })
})
