/**
 * Triage is where photos get lost if anything is wrong.
 *
 * One tap per photo is the whole design, so the screen has to stay correct
 * under a thumb that outruns React's render loop -- and it has to hand its
 * decisions to the upload queue rather than filing them itself, because it is
 * allowed to unmount before a slow upload has returned an id.
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Item } from '../../api/types'
import Triage from '../Triage'

const h = vi.hoisted(() => {
  const state: {
    subscriber: ((uploads: unknown[]) => void) | null
    uploads: unknown[]
  } = { subscriber: null, uploads: [] }

  return {
    state,
    navigate: vi.fn(),
    queue: {
      subscribe: vi.fn((fn: (uploads: unknown[]) => void) => {
        state.subscriber = fn
        fn(state.uploads)
        return () => {
          state.subscriber = null
        }
      }),
      decide: vi.fn(),
      decideExisting: vi.fn(),
      clearCompleted: vi.fn(),
      retry: vi.fn(),
      pending: vi.fn(() => 0),
    },
  }
})

vi.mock('../../api/uploadQueue', () => ({ uploadQueue: h.queue }))
vi.mock('../../api/client', () => ({
  api: {
    listItems: vi.fn(async () => []),
    imageUrl: (id: string, variant: string) => `/api/items/${id}/image/${variant}`,
  },
}))
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => h.navigate }
})

const { api } = await import('../../api/client')

function upload(over: Record<string, unknown> = {}) {
  return {
    key: `client-${Math.random().toString(16).slice(2)}`,
    file: new File(['x'], 'p.jpg'),
    previewUrl: 'blob:local',
    state: 'done',
    progress: 1,
    attempts: 1,
    itemId: `item-${Math.random().toString(16).slice(2)}`,
    ...over,
  }
}

function draft(over: Partial<Item> = {}): Item {
  return {
    id: 'draft-1',
    status: 'draft',
    category: null,
    name: null,
    name_source: 'auto',
    brand: null,
    color: null,
    dominant_hex: null,
    notes: null,
    bg_method: null,
    error: null,
    width: null,
    height: null,
    created_at: '2026-01-01T00:00:00Z',
    ...over,
  }
}

/** Render with a given set of in-flight uploads and server-side drafts. */
async function show(uploads: unknown[] = [], drafts: Item[] = []) {
  h.state.uploads = uploads
  vi.mocked(api.listItems).mockResolvedValue(drafts as never)
  const view = render(
    <MemoryRouter>
      <Triage />
    </MemoryRouter>,
  )
  // Let the mount-time draft fetch resolve. Deliberately not a wait on a card
  // count: the deck is deduplicated, so the count is a thing under test.
  await act(async () => {
    await Promise.resolve()
  })
  return view
}

beforeEach(() => {
  h.state.subscriber = null
  h.state.uploads = []
  h.navigate.mockReset()
  Object.values(h.queue).forEach((fn) => vi.mocked(fn).mockClear())
  h.queue.pending.mockReturnValue(0)
  vi.mocked(api.listItems).mockReset().mockResolvedValue([] as never)
})

describe('the decision path', () => {
  it('files two fast taps against two different photos', async () => {
    // The hazard: both taps land before React re-renders. If the target were
    // read from a `current` captured at render time, both would resolve to the
    // same card -- the first decision overwritten, the second photo never
    // filed at all, and no error anywhere.
    const a = upload()
    const b = upload()
    await show([a, b])

    act(() => {
      fireEvent.click(screen.getByRole('button', { name: 'Top' }))
      fireEvent.click(screen.getByRole('button', { name: 'Bottom' }))
    })

    expect(h.queue.decide).toHaveBeenCalledTimes(2)
    const keys = h.queue.decide.mock.calls.map((c) => c[0])
    expect(new Set(keys).size).toBe(2)
    expect(keys).toEqual([a.key, b.key])
    expect(h.queue.decide.mock.calls.map((c) => c[1].category)).toEqual(['top', 'bottom'])
  })

  it('hands an upload to decide() under its client key', async () => {
    const a = upload()
    await show([a])

    await userEvent.click(screen.getByRole('button', { name: 'Top' }))

    expect(h.queue.decide).toHaveBeenCalledWith(a.key, { category: 'top', name: undefined })
    expect(h.queue.decideExisting).not.toHaveBeenCalled()
  })

  it('hands a resumed draft to decideExisting() under its item id', async () => {
    // A resumed draft's card key IS its item id. Routing it through decide()
    // would PATCH /api/items/<client-key>, 404, and lose the photo.
    await show([], [draft({ id: 'draft-7' })])

    await userEvent.click(screen.getByRole('button', { name: 'Top' }))

    expect(h.queue.decideExisting).toHaveBeenCalledWith('draft-7', {
      category: 'top',
      name: undefined,
    })
    expect(h.queue.decide).not.toHaveBeenCalled()
  })

  it('passes a typed name along, trimmed', async () => {
    await show([upload()])

    await userEvent.type(screen.getByLabelText('Item name'), '  Linen Shirt  ')
    await userEvent.click(screen.getByRole('button', { name: 'Top' }))

    expect(h.queue.decide.mock.calls[0][1]).toEqual({ category: 'top', name: 'Linen Shirt' })
  })

  it('clears the name field between photos', async () => {
    await show([upload(), upload()])

    await userEvent.type(screen.getByLabelText('Item name'), 'Linen Shirt')
    await userEvent.click(screen.getByRole('button', { name: 'Top' }))

    expect(screen.getByLabelText('Item name')).toHaveValue('')
  })
})

describe('resuming', () => {
  it('offers drafts left behind by an earlier session', async () => {
    await show([], [draft({ id: 'draft-1' }), draft({ id: 'draft-2' })])
    expect(screen.getByText('2 to sort')).toBeInTheDocument()
  })

  it('does not show a draft twice when its upload is still in the queue', async () => {
    // The upload row and the server draft are the same garment; counting both
    // would ask the user to sort the same photo twice.
    const a = upload({ itemId: 'draft-1' })
    await show([a], [draft({ id: 'draft-1' })])

    expect(screen.getByText('1 to sort')).toBeInTheDocument()
  })

  it('lets a failed cutout be filed anyway, showing the original photo', async () => {
    await show([], [draft({ id: 'draft-1', error: 'provider exploded' })])

    expect(screen.getByText(/Background removal failed/)).toBeInTheDocument()
    expect(screen.getByAltText('Photo awaiting a category')).toHaveAttribute(
      'src',
      '/api/items/draft-1/image/original',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Top' }))
    expect(h.queue.decideExisting).toHaveBeenCalled()
  })

  it('leaves failed uploads out of the deck', async () => {
    await show([upload(), upload({ state: 'error', error: 'network error' })])
    expect(screen.getByText('1 to sort')).toBeInTheDocument()
  })
})

describe('bulk mode', () => {
  it('assigns one slot across the whole selection', async () => {
    const a = upload()
    const b = upload()
    const c = upload()
    await show([a, b, c])

    await userEvent.click(screen.getByRole('button', { name: 'Select many' }))
    const cards = screen.getAllByRole('button', { name: '' })
    await userEvent.click(cards[0])
    await userEvent.click(cards[1])
    expect(screen.getByText('Set all 2 to…')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Bottom' }))

    expect(h.queue.decide).toHaveBeenCalledTimes(2)
    expect(h.queue.decide.mock.calls.map((call) => call[0]).sort()).toEqual([a.key, b.key].sort())
    // Bulk assignment is category-only -- there is nowhere to type a name.
    expect(h.queue.decide.mock.calls.every((call) => call[1].name === undefined)).toBe(true)
  })

  it('routes each selected card by its own origin', async () => {
    const a = upload()
    await show([a], [draft({ id: 'draft-5' })])

    await userEvent.click(screen.getByRole('button', { name: 'Select many' }))
    const cards = screen.getAllByRole('button', { name: '' })
    await userEvent.click(cards[0])
    await userEvent.click(cards[1])
    await userEvent.click(screen.getByRole('button', { name: 'Shoes' }))

    expect(h.queue.decide).toHaveBeenCalledWith(a.key, { category: 'shoes' })
    expect(h.queue.decideExisting).toHaveBeenCalledWith('draft-5', { category: 'shoes' })
  })

  it('disables the slot buttons until something is selected', async () => {
    await show([upload()])
    await userEvent.click(screen.getByRole('button', { name: 'Select many' }))

    expect(screen.getByText('Tap photos to select')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Top' })).toBeDisabled()
  })

  it('clears the selection after assigning', async () => {
    await show([upload(), upload()])
    await userEvent.click(screen.getByRole('button', { name: 'Select many' }))
    await userEvent.click(screen.getAllByRole('button', { name: '' })[0])
    await userEvent.click(screen.getByRole('button', { name: 'Hat' }))

    expect(screen.getByText('Tap photos to select')).toBeInTheDocument()
  })
})

describe('finishing', () => {
  it('offers the closet once every photo is sorted', async () => {
    await show([upload()])
    await userEvent.click(screen.getByRole('button', { name: 'Top' }))

    expect(await screen.findByText('All sorted')).toBeInTheDocument()
    expect(screen.getByText('1 photo filed.')).toBeInTheDocument()
  })

  it('releases finished uploads on the way out', async () => {
    await show([upload()])
    await userEvent.click(screen.getByRole('button', { name: 'Top' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Go to closet' }))

    expect(h.queue.clearCompleted).toHaveBeenCalled()
    expect(h.navigate).toHaveBeenCalledWith('/')
  })

  it('leaves without sorting, keeping the decisions already made', async () => {
    await show([upload(), upload()])
    await userEvent.click(screen.getByRole('button', { name: 'Finish later' }))

    expect(h.navigate).toHaveBeenCalledWith('/')
  })

  it('offers a retry for uploads that never landed', async () => {
    const bad = upload({ state: 'error', error: 'network error' })
    await show([bad])

    expect(await screen.findByText(/1 upload failed/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(h.queue.retry).toHaveBeenCalledWith(bad.key)
  })
})
