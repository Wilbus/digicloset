export type Category = 'top' | 'bottom' | 'shoes' | 'hat'
export type ItemStatus = 'draft' | 'processing' | 'ready' | 'failed'

export interface Item {
  id: string
  status: ItemStatus
  category: Category | null
  name: string | null
  name_source: 'auto' | 'user'
  brand: string | null
  color: string | null
  dominant_hex: string | null
  notes: string | null
  bg_method: string | null
  error: string | null
  width: number | null
  height: number | null
  created_at: string
}

export interface User {
  id: string
  email: string
}

export const CATEGORY_ORDER: Category[] = ['hat', 'top', 'bottom', 'shoes']

export const CATEGORY_LABELS: Record<Category, string> = {
  hat: 'Hat',
  top: 'Top',
  bottom: 'Bottom',
  shoes: 'Shoes',
}
