/**
 * The saved-outfit grid.
 *
 * The subtle part is rename: PUT replaces the whole outfit, so a name-only body
 * would quietly empty it. Everything else is ordinary CRUD over a confirm().
 */
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Outfit } from '../../api/types'
import Outfits from '../Outfits'

const h = vi.hoisted(() => ({ navigate: vi.fn() }))

vi.mock('../../api/client', () => ({
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message)
    }
  },
  api: {
    listOutfits: vi.fn(async () => []),
    updateOutfit: vi.fn(async () => ({})),
    deleteOutfit: vi.fn(async () => undefined),
    outfitRenderUrl: (id: string, variant: string) => `/api/outfits/${id}/render/${variant}`,
    outfitRender: vi.fn(async () => 'blob:full'),
    health: vi.fn(async () => ({ tryon_providers: ['fashn'] })),
    startTryOn: vi.fn(async () => ({ signature: 'a'.repeat(16), status: 'queued' })),
    tryOnJob: vi.fn(async () => ({ signature: 'a'.repeat(16), status: 'done' })),
    tryOnImageUrl: (sig: string) => `/api/tryon/${sig}/image`,
  },
}))
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => h.navigate }
})

const { api, ApiError } = await import('../../api/client')

function outfit(over: Partial<Outfit> = {}): Outfit {
  return {
    id: 'outfit-1',
    name: 'Friday',
    person_photo_id: 'person-3',
    items: [
      { item_id: 'item-a', scale: 1.2, x: null, y: 0.4, rotation: null },
      { item_id: 'item-b', scale: null, x: null, y: null, rotation: null },
    ],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...over,
  } as Outfit
}

async function show(outfits: Outfit[] = [outfit()]) {
  vi.mocked(api.listOutfits).mockResolvedValue(outfits as never)
  render(
    <MemoryRouter>
      <Outfits />
    </MemoryRouter>,
  )
  await screen.findByText('Saved outfits')
  if (outfits.length) await screen.findByText(outfits[0].name)
  else await screen.findByText('Nothing saved yet.')
}

beforeEach(() => {
  h.navigate.mockReset()
  vi.mocked(api.listOutfits).mockReset().mockResolvedValue([] as never)
  vi.mocked(api.updateOutfit).mockReset().mockResolvedValue({} as never)
  vi.mocked(api.deleteOutfit).mockReset().mockResolvedValue(undefined as never)
  vi.mocked(api.health)
    .mockReset()
    .mockResolvedValue({ tryon_providers: ['fashn'] } as never)
  vi.mocked(api.startTryOn)
    .mockReset()
    .mockResolvedValue({ signature: 'a'.repeat(16), status: 'queued', seed: 42 } as never)
  vi.mocked(api.tryOnJob)
    .mockReset()
    .mockResolvedValue({ signature: 'a'.repeat(16), status: 'done', skipped: [], seed: 42 } as never)
})

describe('renaming', () => {
  it('resends the whole outfit, not just the new name', async () => {
    // PUT is a full replace and `items` defaults to empty server-side. A
    // name-only body would rename the outfit and empty it in the same call.
    const o = outfit()
    await show([o])

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const field = screen.getByLabelText('Outfit name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Saturday')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateOutfit).toHaveBeenCalledWith('outfit-1', {
      name: 'Saturday',
      person_photo_id: 'person-3',
      items: o.items,
    })
  })

  it('renames on Enter', async () => {
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const field = screen.getByLabelText('Outfit name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Saturday{Enter}')

    expect(api.updateOutfit).toHaveBeenCalled()
  })

  it('does nothing when the name is unchanged', async () => {
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateOutfit).not.toHaveBeenCalled()
  })

  it('does nothing when the name is blanked', async () => {
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    await userEvent.clear(screen.getByLabelText('Outfit name'))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateOutfit).not.toHaveBeenCalled()
  })

  it('reports a rename that failed', async () => {
    vi.mocked(api.updateOutfit).mockRejectedValue(new ApiError(409, 'name already used'))
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const field = screen.getByLabelText('Outfit name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Saturday')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('name already used')).toBeInTheDocument()
  })

  it('backs out without saving', async () => {
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    await userEvent.type(screen.getByLabelText('Outfit name'), 'zzz')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))

    expect(api.updateOutfit).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Outfit name')).not.toBeInTheDocument()
  })
})

describe('deleting', () => {
  it('is gated behind a confirmation', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(api.deleteOutfit).not.toHaveBeenCalled()
  })

  it('deletes and refreshes once confirmed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(api.deleteOutfit).toHaveBeenCalledWith('outfit-1')
    await waitFor(() => expect(api.listOutfits).toHaveBeenCalledTimes(2))
  })

  it('reports a delete that failed instead of throwing', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.mocked(api.deleteOutfit).mockRejectedValue(new ApiError(500, 'storage offline'))
    await show()

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(await screen.findByText('storage offline')).toBeInTheDocument()
  })
})

describe('navigation', () => {
  it('opens the builder for an existing outfit', async () => {
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(h.navigate).toHaveBeenCalledWith('/build?outfit=outfit-1')
  })

  it('points an empty closet at the builder', async () => {
    await show([])
    await userEvent.click(screen.getByRole('button', { name: 'Build an outfit' }))
    expect(h.navigate).toHaveBeenCalledWith('/build')
  })

  it('summarises each outfit', async () => {
    await show([outfit()])
    expect(screen.getByText(/2 pieces/)).toBeInTheDocument()
  })

  it('uses the singular for a one-piece outfit', async () => {
    await show([outfit({ items: [{ item_id: 'a', scale: null, x: null, y: null, rotation: null }] })])
    expect(screen.getByText(/1 piece[^s]/)).toBeInTheDocument()
  })
})

describe('trying an outfit on', () => {
  it('is offered when a provider is configured', async () => {
    await show()
    expect(screen.getByRole('button', { name: 'On me' })).toBeEnabled()
  })

  it('says so rather than looking dead when nothing is configured', async () => {
    vi.mocked(api.health).mockResolvedValueOnce({ tryon_providers: [] } as never)
    await show()

    const button = await screen.findByRole('button', { name: 'On me' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('title', expect.stringContaining("isn't set up yet"))
  })

  it('polls a running job and shows the picture when it lands', async () => {
    vi.mocked(api.startTryOn).mockResolvedValueOnce({
      signature: 'b'.repeat(16),
      status: 'running',
    } as never)
    vi.mocked(api.tryOnJob).mockResolvedValue({
      signature: 'b'.repeat(16),
      status: 'done',
      skipped: [],
      seed: 42,
    } as never)

    await show()
    await userEvent.click(screen.getByRole('button', { name: 'On me' }))

    // While it runs the button reports progress rather than inviting a second go.
    expect(await screen.findByRole('button', { name: /Generating/ })).toBeDisabled()

    const image = await screen.findByRole('img', { name: 'Friday on you' }, { timeout: 4000 })
    expect(image).toHaveAttribute('src', `/api/tryon/${'b'.repeat(16)}/image`)
  })

  it('shows a cached try-on immediately', async () => {
    vi.mocked(api.startTryOn).mockResolvedValueOnce({
      signature: 'c'.repeat(16),
      status: 'done',
      skipped: [],
      seed: 42,
    } as never)

    await show()
    await userEvent.click(screen.getByRole('button', { name: 'On me' }))

    expect(await screen.findByRole('img', { name: 'Friday on you' })).toBeInTheDocument()
    expect(api.tryOnJob).not.toHaveBeenCalled()
  })

  it('offers a retry and shows why it failed', async () => {
    vi.mocked(api.startTryOn).mockResolvedValueOnce({
      signature: 'd'.repeat(16),
      status: 'failed',
      error: 'chatgpt: HTTP 429: You have no credits remaining.',
      skipped: [],
      seed: 42,
    } as never)

    await show()
    await userEvent.click(screen.getByRole('button', { name: 'On me' }))

    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument()
    // As visible text, not a title attribute: the phone this is built for
    // cannot hover, so a tooltip is the same as saying nothing.
    expect(screen.getByText(/You have no credits remaining/)).toBeInTheDocument()
  })

  it('surfaces a refusal to start instead of throwing', async () => {
    vi.mocked(api.startTryOn).mockRejectedValueOnce(
      new ApiError(409, 'add a photo of yourself first'),
    )

    await show()
    await userEvent.click(screen.getByRole('button', { name: 'On me' }))

    expect(await screen.findByText('add a photo of yourself first')).toBeInTheDocument()
  })

  it('re-seeds rather than repeating itself on try again', async () => {
    vi.mocked(api.startTryOn).mockResolvedValueOnce({
      signature: 'e'.repeat(16),
      status: 'done',
      skipped: [],
      seed: 42,
    } as never)

    await show()
    await userEvent.click(screen.getByRole('button', { name: 'On me' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))

    expect(api.startTryOn).toHaveBeenLastCalledWith('outfit-1', { seed: 43 })
  })
})
