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

export interface Person {
  id: string
  name: string
  is_default: boolean
  background_removed: boolean
  /** Segmentation has run, so a try-on can protect the background. */
  segmented: boolean
  width: number | null
  height: number | null
  created_at: string
}

export interface OutfitItem {
  item_id: string
  z_index?: number | null
  x?: number | null
  y?: number | null
  scale?: number | null
  rotation?: number | null
}

/** The body both POST /api/outfits and PUT /api/outfits/{id} take. */
export interface OutfitBody {
  name: string
  person_photo_id?: string | null
  items: OutfitItem[]
}

export interface Outfit {
  id: string
  name: string
  person_photo_id: string | null
  items: OutfitItem[]
  created_at: string
  updated_at: string
}

export type TryOnStrategy = 'sheet' | 'layered'

export interface TryOnJob {
  signature: string
  outfit_id: string
  status: 'queued' | 'running' | 'done' | 'failed'
  strategy: TryOnStrategy
  seed: number
  provider: string | null
  skipped: string[]
  error: string | null
  attempts: number
}

export interface Health {
  status: string
  version: string
  providers: string[]
  tryon_providers: string[]
  tryon_strategies: TryOnStrategy[]
  tryon_default_strategy: TryOnStrategy
  schema_version: number
}

export interface LayoutRules {
  canvas: { width: number; height: number }
  categories: {
    slug: Category
    label: string
    order: number
    band: { x0: number; y0: number; x1: number; y1: number; z: number }
  }[]
}
