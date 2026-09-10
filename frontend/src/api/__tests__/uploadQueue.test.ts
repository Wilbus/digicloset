/**
 * The upload queue is the most failure-prone client code in the app: it holds
 * decisions across a page unmount, retries against a flaky phone connection,
 * and maps two different kinds of uuid onto each other. Both of the last two
 * bug-fix commits landed here.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { UploadQueue, uuid4 } from '../uploadQueue'

vi.mock('../client', () => ({
  api: { updateItem: vi.fn(async () => ({})) },
}))
const { api } = await import('../client')
const updateItem = vi.mocked(api.updateItem)

// --- XHR double -------------------------------------------------------------

type Scripted = { status: number; body: string } | { networkError: true }

class FakeXHR {
  static script: Scripted[] = []
  static sent: { url: string; key: string | null }[] = []

  upload = { onprogress: null as ((e: ProgressEvent) => void) | null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  withCredentials = false
  status = 0
  responseText = ''
  private url = ''

  open(_method: string, url: string) {
    this.url = url
  }

  send(form: FormData) {
    const next: Scripted = FakeXHR.script.shift() ?? {
      status: 201,
      body: JSON.stringify({ id: `server-${FakeXHR.sent.length}` }),
    }
    FakeXHR.sent.push({ url: this.url, key: form.get('upload_key') as string | null })
    // A microtask, not a timer: these tests use fake timers for the retry
    // backoff, and a faked timer here would deadlock the request itself.
    void Promise.resolve().then(() => {
      if ('networkError' in next) {
        this.onerror?.()
        return
      }
      this.upload.onprogress?.({ lengthComputable: true, loaded: 5, total: 10 } as ProgressEvent)
      this.status = next.status
      this.responseText = next.body
      this.onload?.()
    })
  }
}

function photo(name = 'IMG_4821.jpg') {
  return new File(['bytes'], name, { type: 'image/jpeg' })
}

/** Let the queue's promise chain settle without advancing any timer. */
async function settle(times = 8) {
  for (let i = 0; i < times; i += 1) await Promise.resolve()
}

beforeEach(() => {
  FakeXHR.script = []
  FakeXHR.sent = []
  updateItem.mockClear()
  updateItem.mockImplementation(async () => ({}) as never)
  vi.stubGlobal('XMLHttpRequest', FakeXHR)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

// --- uuid4 ------------------------------------------------------------------

describe('uuid4', () => {
  const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

  it('produces a well-formed v4 uuid', () => {
    expect(uuid4()).toMatch(V4)
  })

  it('sets the version and variant bits', () => {
    for (let i = 0; i < 50; i += 1) {
      const id = uuid4()
      expect(id[14]).toBe('4')
      expect('89ab').toContain(id[19])
    }
  })

  it('does not repeat', () => {
    const seen = new Set(Array.from({ length: 500 }, () => uuid4()))
    expect(seen.size).toBe(500)
  })

  it('still works with no crypto.getRandomValues', () => {
    // The deployed context: plain HTTP on a LAN address. crypto.randomUUID is
    // undefined there, which is the whole reason this helper exists -- but the
    // fallback path itself has to hold up too.
    vi.stubGlobal('crypto', {})
    expect(uuid4()).toMatch(V4)
  })
})

// --- uploading --------------------------------------------------------------

describe('uploading', () => {
  it('adds files as queued uploads with a local preview', () => {
    const q = new UploadQueue()
    const added = q.add([photo('a.jpg'), photo('b.jpg')])

    expect(added).toHaveLength(2)
    expect(added.map((u) => u.state)).toEqual(['uploading', 'uploading'])
    expect(added[0].previewUrl).toMatch(/^blob:/)
    expect(added[0].key).not.toBe(added[1].key)
  })

  it('records the server id on success', async () => {
    const q = new UploadQueue()
    FakeXHR.script = [{ status: 201, body: '{"id":"item-1"}' }]
    const [up] = q.add([photo()])
    await settle()

    expect(up.state).toBe('done')
    expect(up.itemId).toBe('item-1')
    expect(up.progress).toBe(1)
  })

  it('sends the SAME upload_key on every attempt', async () => {
    // The server's idempotency key. A fresh key per retry would create a
    // duplicate garment out of one photo.
    vi.useFakeTimers()
    const q = new UploadQueue()
    FakeXHR.script = [
      { networkError: true },
      { networkError: true },
      { status: 201, body: '{"id":"item-1"}' },
    ]
    const [up] = q.add([photo()])

    await vi.advanceTimersByTimeAsync(5000)

    expect(FakeXHR.sent).toHaveLength(3)
    expect(new Set(FakeXHR.sent.map((s) => s.key)).size).toBe(1)
    expect(FakeXHR.sent[0].key).toBe(up.key)
    expect(up.state).toBe('done')
  })

  it('gives up after three attempts and surfaces the reason', async () => {
    vi.useFakeTimers()
    const q = new UploadQueue()
    FakeXHR.script = [
      { status: 500, body: '{"detail":"disk full"}' },
      { status: 500, body: '{"detail":"disk full"}' },
      { status: 500, body: '{"detail":"disk full"}' },
    ]
    const [up] = q.add([photo()])

    await vi.advanceTimersByTimeAsync(10_000)

    expect(up.attempts).toBe(3)
    expect(up.state).toBe('error')
    expect(up.error).toBe('disk full')
  })

  it('falls back to a generic message when the error body is not JSON', async () => {
    vi.useFakeTimers()
    const q = new UploadQueue()
    FakeXHR.script = Array.from({ length: 3 }, () => ({ status: 502, body: '<html>nope' }))
    const [up] = q.add([photo()])

    await vi.advanceTimersByTimeAsync(10_000)

    expect(up.error).toBe('upload failed (502)')
  })

  it('reports a malformed success body rather than resolving with junk', async () => {
    vi.useFakeTimers()
    const q = new UploadQueue()
    FakeXHR.script = Array.from({ length: 3 }, () => ({ status: 201, body: 'not json' }))
    const [up] = q.add([photo()])

    await vi.advanceTimersByTimeAsync(10_000)

    expect(up.error).toBe('malformed server response')
  })

  it('retry() grants exactly one more attempt, because attempts is not reset', async () => {
    vi.useFakeTimers()
    const q = new UploadQueue()
    FakeXHR.script = Array.from({ length: 3 }, () => ({ networkError: true as const }))
    const [up] = q.add([photo()])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(up.state).toBe('error')

    FakeXHR.script = [{ networkError: true }]
    q.retry(up.key)
    await vi.advanceTimersByTimeAsync(10_000)

    // One further request went out, and it failed straight back to error
    // without another backoff round.
    expect(FakeXHR.sent).toHaveLength(4)
    expect(up.state).toBe('error')
  })

  it('retry() ignores an upload that is not in error', async () => {
    const q = new UploadQueue()
    const [up] = q.add([photo()])
    await settle()
    const before = FakeXHR.sent.length

    q.retry(up.key)
    await settle()

    expect(FakeXHR.sent).toHaveLength(before)
  })

  it('runs at most three uploads at once', () => {
    const q = new UploadQueue()
    q.add(Array.from({ length: 6 }, (_, i) => photo(`p${i}.jpg`)))

    // Nothing has settled yet, so the in-flight count is the concurrency cap.
    expect(q.snapshot().filter((u) => u.state === 'uploading')).toHaveLength(3)
    expect(q.snapshot().filter((u) => u.state === 'queued')).toHaveLength(3)
  })
})

// --- decisions --------------------------------------------------------------

describe('decisions', () => {
  it('files a decision made before the upload returned its id', async () => {
    // Triage is meant to outrun the network: the tap lands first.
    const q = new UploadQueue()
    FakeXHR.script = [{ status: 201, body: '{"id":"item-1"}' }]
    const [up] = q.add([photo()])

    q.decide(up.key, { category: 'top' })
    expect(updateItem).not.toHaveBeenCalled()

    await settle()

    expect(updateItem).toHaveBeenCalledWith('item-1', { category: 'top' })
    expect(q.pending()).toBe(0)
  })

  it('never sends a client upload key as an item id', async () => {
    // Both are uuids. PATCHing /api/items/<upload-key> 404s and loses the photo.
    const q = new UploadQueue()
    FakeXHR.script = [{ status: 201, body: '{"id":"item-1"}' }]
    const [up] = q.add([photo()])

    q.decide(up.key, { category: 'top' })
    await settle()

    const ids = updateItem.mock.calls.map((c) => c[0])
    expect(ids).toEqual(['item-1'])
    expect(ids).not.toContain(up.key)
  })

  it('files a resumed server draft against its own id', async () => {
    const q = new UploadQueue()
    q.decideExisting('draft-9', { category: 'bottom', name: 'Jeans' })
    await settle()

    expect(updateItem).toHaveBeenCalledWith('draft-9', { category: 'bottom', name: 'Jeans' })
  })

  it('omits an empty name rather than sending it', async () => {
    const q = new UploadQueue()
    q.decideExisting('draft-9', { category: 'top' })
    await settle()

    expect(updateItem).toHaveBeenCalledWith('draft-9', { category: 'top' })
  })

  it('leaves the item unfiled when the PATCH fails, and retries later', async () => {
    const q = new UploadQueue()
    updateItem.mockRejectedValueOnce(new Error('offline'))

    q.decideExisting('draft-9', { category: 'top' })
    await settle()
    expect(q.pending()).toBe(1) // still outstanding, not lost

    q.decideExisting('draft-9', { category: 'top' })
    await settle()
    expect(q.pending()).toBe(0)
    expect(updateItem).toHaveBeenCalledTimes(2)
  })

  it('notifies subscribers even when the PATCH fails', async () => {
    // The closet stops polling when pending() reaches zero and it gets an
    // event. Without the emit in flush()'s finally it would poll forever.
    const q = new UploadQueue()
    updateItem.mockRejectedValueOnce(new Error('offline'))
    const seen = vi.fn()
    q.subscribe(seen)
    const before = seen.mock.calls.length

    q.decideExisting('draft-9', { category: 'top' })
    await settle()

    expect(seen.mock.calls.length).toBeGreaterThan(before)
  })

  it('counts only unfiled decisions as pending', async () => {
    const q = new UploadQueue()
    updateItem.mockRejectedValue(new Error('offline'))

    q.decideExisting('a', { category: 'top' })
    q.decideExisting('b', { category: 'bottom' })
    await settle()
    expect(q.pending()).toBe(2)

    updateItem.mockImplementation(async () => ({}) as never)
    q.decideExisting('a', { category: 'top' })
    await settle()
    expect(q.pending()).toBe(1)
  })
})

// --- cleanup ----------------------------------------------------------------

describe('clearCompleted', () => {
  it('drops finished uploads and releases their blob urls', async () => {
    const revoke = vi.spyOn(URL, 'revokeObjectURL')
    const q = new UploadQueue()
    const [up] = q.add([photo()])
    await settle()

    q.clearCompleted()

    expect(q.snapshot()).toHaveLength(0)
    expect(revoke).toHaveBeenCalledWith(up.previewUrl)
  })

  it('keeps an upload whose decision has not landed yet', async () => {
    // The upload row is the only key -> itemId mapping there is. Dropping it
    // would strand the decision with no way to address the item.
    const q = new UploadQueue()
    updateItem.mockRejectedValue(new Error('offline'))
    const [up] = q.add([photo()])
    await settle()

    q.decide(up.key, { category: 'top' })
    await settle()
    q.clearCompleted()

    expect(q.snapshot()).toHaveLength(1)
    expect(q.pending()).toBe(1)
  })
})
