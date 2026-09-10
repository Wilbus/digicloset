/**
 * Editing a garment in the closet. Nothing chosen during triage is final, so
 * this is the screen where a mistake gets corrected -- which makes an edit that
 * silently fails, or silently discards what was typed, the worst outcome here.
 */
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Item } from '../../api/types'
import ItemCard from '../ItemCard'

vi.mock('../../api/client', () => ({
  ApiError: class ApiError extends Error {
    constructor(public status: number, message: string) {
      super(message)
    }
  },
  api: {
    updateItem: vi.fn(async () => ({})),
    deleteItem: vi.fn(async () => undefined),
    reprocess: vi.fn(async () => ({})),
    imageUrl: (id: string, variant: string) => `/api/items/${id}/image/${variant}`,
  },
}))
const { api } = await import('../../api/client')

function item(over: Partial<Item> = {}): Item {
  return {
    id: 'item-1',
    status: 'ready',
    category: 'top',
    name: 'Navy Top',
    name_source: 'auto',
    brand: null,
    color: null,
    dominant_hex: null,
    notes: null,
    bg_method: 'fake',
    error: null,
    width: 400,
    height: 600,
    created_at: '2026-01-01T00:00:00Z',
    ...over,
  }
}

beforeEach(() => {
  vi.mocked(api.updateItem).mockReset().mockResolvedValue({} as never)
  vi.mocked(api.deleteItem).mockReset().mockResolvedValue(undefined as never)
  vi.mocked(api.reprocess).mockReset().mockResolvedValue({} as never)
})

describe('status display', () => {
  it('badges an item whose cutout is still running', () => {
    render(<ItemCard item={item({ status: 'processing' })} onChanged={vi.fn()} />)
    expect(screen.getByText(/Cutting out/)).toBeInTheDocument()
  })

  it('badges a failed cutout and offers a retry', async () => {
    const onChanged = vi.fn()
    render(<ItemCard item={item({ status: 'failed' })} onChanged={onChanged} />)
    expect(screen.getByText('Cutout failed')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(api.reprocess).toHaveBeenCalledWith('item-1')
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('offers no retry while the item is fine', () => {
    render(<ItemCard item={item()} onChanged={vi.fn()} />)
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('falls back to the original photo when there is no cutout', () => {
    // A failed cutout still has the photo you took -- showing nothing would
    // look like the upload was lost.
    render(<ItemCard item={item({ status: 'failed' })} onChanged={vi.fn()} />)
    expect(screen.getByRole('img')).toHaveAttribute(
      'src',
      '/api/items/item-1/image/original',
    )
  })

  it('shows the cutout thumbnail once ready', () => {
    render(<ItemCard item={item()} onChanged={vi.fn()} />)
    expect(screen.getByRole('img')).toHaveAttribute('src', '/api/items/item-1/image/thumb')
  })
})

describe('renaming', () => {
  it('saves a new name and tells the closet to refresh', async () => {
    const onChanged = vi.fn()
    render(<ItemCard item={item()} onChanged={onChanged} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const field = screen.getByLabelText('Item name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Linen Shirt')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateItem).toHaveBeenCalledWith('item-1', { name: 'Linen Shirt' })
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('saves on Enter', async () => {
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const field = screen.getByLabelText('Item name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Linen Shirt{Enter}')

    expect(api.updateItem).toHaveBeenCalledWith('item-1', { name: 'Linen Shirt' })
  })

  it('does not keep showing a stale error after backing out', async () => {
    vi.mocked(api.updateItem).mockRejectedValue(new Error('offline'))
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByText(/could not save/i)).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))

    expect(screen.queryByText(/could not save/i)).not.toBeInTheDocument()
  })

  it('cancels without saving', async () => {
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.type(screen.getByLabelText('Item name'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))

    expect(api.updateItem).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Item name')).not.toBeInTheDocument()
  })

  it('keeps the editor open and explains itself when the save fails', async () => {
    // Otherwise a failed rename is indistinguishable from a successful one:
    // the editor closes, the old name is still on screen, and the user assumes
    // the app is just slow.
    vi.mocked(api.updateItem).mockRejectedValue(new Error('offline'))
    const onChanged = vi.fn()
    render(<ItemCard item={item()} onChanged={onChanged} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(screen.getByLabelText('Item name')).toBeInTheDocument())
    expect(screen.getByText(/could not save/i)).toBeInTheDocument()
    expect(onChanged).not.toHaveBeenCalled()
  })
})

describe('recategorising', () => {
  it('moves the garment to another slot without pinning its name', async () => {
    // An untouched auto name must not be sent back: the server treats any name
    // it receives as user-chosen, and that is permanent -- it would freeze
    // wording chosen for the slot this garment is leaving.
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.selectOptions(screen.getByLabelText('Category'), 'shoes')

    expect(api.updateItem).toHaveBeenCalledWith('item-1', { category: 'shoes' })
  })

  it('does not discard a name typed just before the slot was changed', async () => {
    // The select saves immediately. Sending only the category throws away what
    // is sitting in the name field, with no hint that it happened.
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const field = screen.getByLabelText('Item name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Linen Shirt')
    await userEvent.selectOptions(screen.getByLabelText('Category'), 'shoes')

    expect(api.updateItem).toHaveBeenCalledWith('item-1', {
      category: 'shoes',
      name: 'Linen Shirt',
    })
  })
})

describe('deleting', () => {
  it('does nothing when the confirmation is dismissed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<ItemCard item={item()} onChanged={vi.fn()} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(api.deleteItem).not.toHaveBeenCalled()
  })

  it('deletes once confirmed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const onChanged = vi.fn()
    render(<ItemCard item={item()} onChanged={onChanged} />)

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))

    expect(api.deleteItem).toHaveBeenCalledWith('item-1')
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })
})
