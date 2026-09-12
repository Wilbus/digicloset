import type {
  Category,
  Health,
  Item,
  LayoutRules,
  Outfit,
  OutfitBody,
  Person,
  TryOnJob,
  TryOnStrategy,
  User,
} from './types'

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

/**
 * Fetches an image and hands back a blob URL. The caller owns revocation.
 *
 * Separate from `request` because the body is bytes, not JSON -- but it unwraps
 * errors the same way, so a failed render still surfaces the server's reason.
 */
async function blobRequest(path: string, init: RequestInit = {}): Promise<string> {
  const resp = await fetch(path, {
    credentials: 'include',
    headers: init.body ? { 'Content-Type': 'application/json' } : {},
    ...init,
  })
  if (!resp.ok) {
    let detail = resp.statusText
    try {
      detail = (await resp.json()).detail ?? detail
    } catch {
      /* keep the status text */
    }
    throw new ApiError(resp.status, detail)
  }
  return URL.createObjectURL(await resp.blob())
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

  /** Re-cut the whole closet from the archived originals. */
  recut: (method?: string) =>
    request<{ queued: number; skipped: number; method: string }>(
      `/api/items/recut${method ? `?method=${method}` : ''}`,
      { method: 'POST' },
    ),

  reprocess: (id: string, method?: string) =>
    request<Item>(`/api/items/${id}/reprocess${method ? `?method=${method}` : ''}`, {
      method: 'POST',
    }),

  imageUrl: (id: string, variant: 'thumb' | 'white' | 'cutout' | 'original') =>
    `/api/items/${id}/image/${variant}`,

  // --- people -------------------------------------------------------------
  listPersons: () => request<Person[]>('/api/persons'),

  uploadPerson: (file: File, removeBackground = false) => {
    const form = new FormData()
    form.append('file', file)
    form.append('remove_background', String(removeBackground))
    return request<Person>('/api/persons', { method: 'POST', body: form })
  },

  updatePerson: (
    id: string,
    patch: { name?: string; is_default?: boolean; background_removed?: boolean },
  ) => request<Person>(`/api/persons/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),

  deletePerson: (id: string) => request<void>(`/api/persons/${id}`, { method: 'DELETE' }),

  personImageUrl: (id: string) => `/api/persons/${id}/image`,

  // --- outfits ------------------------------------------------------------
  listOutfits: () => request<Outfit[]>('/api/outfits'),

  getOutfit: (id: string) => request<Outfit>(`/api/outfits/${id}`),

  saveOutfit: (body: OutfitBody) =>
    request<Outfit>('/api/outfits', { method: 'POST', body: JSON.stringify(body) }),

  updateOutfit: (id: string, body: OutfitBody) =>
    request<Outfit>(`/api/outfits/${id}`, { method: 'PUT', body: JSON.stringify(body) }),

  deleteOutfit: (id: string) => request<void>(`/api/outfits/${id}`, { method: 'DELETE' }),

  /** For <img src>: the browser's own cache and our ETag do the work. */
  outfitRenderUrl: (id: string, variant: 'full' | 'thumb') =>
    `/api/outfits/${id}/render/${variant}`,

  /** For the lightbox, where a failure needs to say why. */
  outfitRender: (id: string, variant: 'full' | 'thumb') =>
    blobRequest(`/api/outfits/${id}/render/${variant}`),

  // --- try-on ---------------------------------------------------------------
  startTryOn: (
    outfitId: string,
    body: { strategy?: TryOnStrategy; seed?: number; provider?: string; person_id?: string } = {},
  ) =>
    request<TryOnJob>(`/api/outfits/${outfitId}/tryon`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  tryOnJob: (signature: string) => request<TryOnJob>(`/api/tryon/${signature}`),

  /** For <img src>: the ETag does the caching, so no blob bookkeeping. */
  tryOnImageUrl: (signature: string) => `/api/tryon/${signature}/image`,

  health: () => request<Health>('/api/health'),

  // --- preview ------------------------------------------------------------
  layoutRules: () => request<LayoutRules>('/api/layout-rules'),

  /**
   * Renders server-side and hands back a blob URL.
   *
   * Deliberately not mirrored client-side: the server owns the layout maths,
   * so a preview can never disagree with the outfit that gets saved.
   */
  preview: (
    kind: 'flatlay',
    body: { item_ids: string[]; overrides?: Record<string, object> },
  ): Promise<string> =>
    blobRequest(`/api/preview/${kind}`, { method: 'POST', body: JSON.stringify(body) }),
}
