import type { Category, Item, User } from './types'

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, {
    // Same origin in production, proxied in dev -- either way the session
    // cookie must ride along.
    credentials: 'include',
    headers: init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' },
    ...init,
  })

  if (!resp.ok) {
    let detail = resp.statusText
    try {
      const body = await resp.json()
      // FastAPI validation errors arrive as a list of per-field objects.
      detail = Array.isArray(body.detail)
        ? body.detail.map((d: { msg: string }) => d.msg).join('; ')
        : (body.detail ?? detail)
    } catch {
      /* keep the status text */
    }
    throw new ApiError(resp.status, detail)
  }
  return resp.status === 204 ? (undefined as T) : resp.json()
}

export const api = {
  // --- auth ---------------------------------------------------------------
  register: (email: string, password: string) =>
    request<User>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  login: (email: string, password: string) =>
    request<User>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  logout: () => request<void>('/api/auth/logout', { method: 'POST' }),

  me: () => request<User>('/api/auth/me'),

  // --- items --------------------------------------------------------------
  listItems: (opts: { category?: Category; includeDrafts?: boolean } = {}) => {
    const params = new URLSearchParams()
    if (opts.category) params.set('category', opts.category)
    if (opts.includeDrafts) params.set('include_drafts', 'true')
    const query = params.toString()
    return request<Item[]>(`/api/items${query ? `?${query}` : ''}`)
  },

  getItem: (id: string) => request<Item>(`/api/items/${id}`),

  updateItem: (
    id: string,
    patch: Partial<Pick<Item, 'category' | 'name' | 'brand' | 'color' | 'notes'>>,
  ) => request<Item>(`/api/items/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),

  bulkUpdate: (itemIds: string[], category: Category) =>
    request<Item[]>('/api/items/bulk', {
      method: 'POST',
      body: JSON.stringify({ item_ids: itemIds, category }),
    }),

  deleteItem: (id: string) => request<void>(`/api/items/${id}`, { method: 'DELETE' }),

  reprocess: (id: string, method?: string) =>
    request<Item>(`/api/items/${id}/reprocess${method ? `?method=${method}` : ''}`, {
      method: 'POST',
    }),

  imageUrl: (id: string, variant: 'thumb' | 'white' | 'cutout' | 'original') =>
    `/api/items/${id}/image/${variant}`,
}
